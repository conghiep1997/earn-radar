"""Unit tests for Phase 3 executor (prep-bounty, draft-proposal) and tracker (log-time, mark-paid, stats)."""

from pathlib import Path
from datetime import datetime, timezone

from typer.testing import CliRunner

from earn_radar.cli import app
from earn_radar.db import Database
from earn_radar.executor.bounty_prep import prep_bounty
from earn_radar.executor.proposal_drafter import draft_proposal
from earn_radar.hunters.base import Opportunity

runner = CliRunner()


def test_prep_bounty_and_draft_proposal(tmp_path: Path, monkeypatch) -> None:
    opp = Opportunity(
        id=42,
        source="github_bounty",
        external_id="gh-42",
        kind="bounty",
        title="Fix async timeout",
        url="https://github.com/acme/repo/issues/42",
        repo_or_company="acme/repo",
        reward_usd=150.0,
        created_at="2026-12-14T00:00:00Z",
    )
    opp.language = "python"
    opp.reward_amount = 150
    opp.currency = "USD"
    opp.payout_type = "fixed"
    opp.reward_confirmed = True
    opp.requires_application = False
    opp.requires_interview = False
    opp.upfront_cost = False
    opp.deliverable = "Fix timeout"
    opp.acceptance_criteria = "Timeout regression test passes"
    opp.submission_method = "Pull request"
    opp.source_state = "open"
    opp.verified_at = datetime.now(timezone.utc).isoformat()
    refreshed = []
    def refresh(item, **kwargs):
        refreshed.append(item.url)
        return item
    monkeypatch.setattr("earn_radar.executor.bounty_prep.refresh_github_opportunity", refresh)
    plan_path = prep_bounty(opp, workspaces_dir=tmp_path, clone=False)
    assert refreshed == [opp.url]
    assert plan_path.exists()
    content = plan_path.read_text(encoding="utf-8")
    assert "ACTION PLAN" in content
    assert "acme/repo" in content

    profile = tmp_path / "my_profile.yaml"
    profile.write_text(
        "name: Alex\nskills:\n  - Python\n  - FastAPI\nportfolio:\n  - https://github.com/alex/demo\n",
        encoding="utf-8",
    )
    proposal = draft_proposal(opp, profile_path=profile)
    assert len(proposal.split()) <= 150
    assert "Python" in proposal
    assert "https://github.com/alex/demo" in proposal


def test_tracker_log_time_mark_paid_and_stats(tmp_path: Path) -> None:
    db_file = tmp_path / "tracker.db"
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("database:\n  path: tracker.db\n", encoding="utf-8")

    db = Database(db_file)
    db.migrate()
    db.upsert_opportunities([
        Opportunity(
            source="github_bounty",
            external_id="1",
            kind="bounty",
            title="Bounty 1",
            url="https://github.com/a/b/issues/1",
            reward_usd=150.0,
            created_at="2026-12-14T00:00:00Z",
        )
    ])

    r1 = runner.invoke(app, ["log-time", "1", "--hours", "2.5", "--config", str(cfg_file), "--db", str(db_file)])
    assert r1.exit_code == 0

    r2 = runner.invoke(app, ["mark-paid", "1", "--usd", "150", "--config", str(cfg_file), "--db", str(db_file)])
    assert r2.exit_code == 0

    r3 = runner.invoke(app, ["stats", "--config", str(cfg_file), "--db", str(db_file)])
    assert r3.exit_code == 0
    assert "$150.00" in r3.output
    assert "$60.00" in r3.output
