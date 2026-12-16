"""Bounty preparation: workspace creation, shallow clone, and ACTION_PLAN.md generation."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from earn_radar.hunters.base import Opportunity
from earn_radar.config import FiltersConfig
from earn_radar.qualification import qualify
from earn_radar.token_market import verify_token_reward
from earn_radar.hunters.github_bounty_hunter import refresh_github_opportunity
from earn_radar.hunters.gitpay_hunter import stored_listing

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _safe_slug(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip(".-")
    return cleaned or "item"


def prep_bounty(
    opp: Opportunity,
    workspaces_dir: Path = Path("workspaces"),
    *,
    clone: bool = True,
    filters: FiltersConfig | None = None,
    gitpay_allowed: bool = False,
) -> Path:
    """Create workspace for a bounty issue, optionally shallow-clone repo, and write ACTION_PLAN.md."""
    if opp.kind != "bounty":
        raise ValueError("Only task bounties can be prepared")
    if stored_listing(opp) is not None and not gitpay_allowed:
        raise ValueError('Gitpay is disabled or payout setup is unverified in the current configuration')
    opp = qualify(verify_token_reward(refresh_github_opportunity(opp, check_availability=True)), filters or FiltersConfig())
    if opp.category != "action_now":
        raise ValueError("; ".join(opp.classification_reasons) or "Opportunity is not actionable")
    raw_id = str(opp.id if opp.id is not None else opp.external_id)
    ws_root = workspaces_dir.resolve()
    ws_dir = (ws_root / f"bounty-{_safe_slug(raw_id)}").resolve()
    if not ws_dir.is_relative_to(ws_root):
        raise ValueError(f"Unsafe workspace path: {ws_dir}")
    ws_dir.mkdir(parents=True, exist_ok=True)

    repo_dir = ws_dir / "repo"
    clone_status = "Skipped"
    if clone and opp.kind == "bounty" and _REPO_RE.fullmatch(opp.repo_or_company or "") and not repo_dir.exists():
        repo_url = f"https://github.com/{opp.repo_or_company}.git"
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        try:
            subprocess.run(
                ["git", "clone", "--depth", "1", "--", repo_url, str(repo_dir)],
                check=True,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                env=env,
                timeout=60,
            )
            clone_status = f"Cloned `{repo_url}` into `{repo_dir}`"
        except (subprocess.SubprocessError, OSError) as exc:
            clone_status = f"Clone failed ({exc}); inspect manually at {opp.url}"
    elif repo_dir.exists():
        clone_status = f"Repo already exists at `{repo_dir}`"

    plan_path = ws_dir / "ACTION_PLAN.md"
    reward_str = f"${opp.reward_usd:g}" if opp.reward_usd is not None else "Unspecified"
    if opp.payout_type == 'token':
        reward_str = f'{opp.reward_amount:g} {opp.currency} (~${opp.reward_usd:.2f} USD at {opp.token_price_checked_at})'
    gitpay = stored_listing(opp)
    if gitpay is not None and opp.reward_usd is not None:
        reward_str = f'${opp.reward_usd:.2f}'
    payout_source = f"\n- **Gitpay listing:** {gitpay['url']}" if gitpay else ''
    plan_content = f"""# ACTION PLAN — {opp.title}

- **Opportunity ID:** {opp.id if opp.id is not None else opp.external_id}
- **Source:** {opp.source}
- **Repo:** {opp.repo_or_company or 'N/A'}
- **Reward:** {reward_str}{payout_source}
- **Acceptance:** {opp.acceptance_criteria}
- **Submission:** {opp.submission_method}
- **URL:** {opp.url}
- **Workspace:** {clone_status}

## 1. Issue Summary
Review the issue details at {opp.url} and reproduce the bug or feature requirement locally.

## 2. Suspected Files & Entrypoints
- Search `{repo_dir}` for keywords from the issue title: `{opp.title}`
- Check recent tests and related modules before editing.

## 3. Test Strategy
- Write a minimal failing test reproducing the issue first.
- Implement the fix with minimal diff.
- Run the repository's test suite and linter.

## 4. Pre-PR Checklist
- [ ] Reproduces issue before fix
- [ ] New/updated unit tests pass
- [ ] Existing test suite passes
- [ ] No unrelated changes or secrets committed
"""
    plan_path.write_text(plan_content, encoding="utf-8")
    return plan_path
