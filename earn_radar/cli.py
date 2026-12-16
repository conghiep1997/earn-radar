"""Typer CLI entrypoint for earn-radar."""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Literal, Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from earn_radar.config import AppConfig, load_config
from earn_radar.db import Database
from earn_radar.executor.bounty_prep import prep_bounty
from earn_radar.executor.proposal_drafter import draft_proposal
from earn_radar.hunters.base import Opportunity
from earn_radar.hunters.devpool_hunter import DevPoolHunter
from earn_radar.hunters.github_bounty_hunter import (
    GitHubBountyHunter,
    GitHubVerificationError,
    refresh_github_opportunity,
)
from earn_radar.hunters.remote_job_hunter import RemoteJobHunter
from earn_radar.hunters.opire_board_hunter import OpireBoardHunter
from earn_radar.hunters.issuehunt_hunter import IssueHuntHunter
from earn_radar.hunters.superteam_earn_hunter import SuperteamEarnHunter
from earn_radar.hunters.gitpay_hunter import GitpayHunter, stored_listing
from earn_radar.notifier.dispatcher import Notifier
from earn_radar.qualification import extract_evidence, qualify
from earn_radar.token_market import verify_token_reward
from earn_radar.scan_report import hourly_job_leads, research_leads, write_scan_report

app = typer.Typer(help="earn-radar: Find paid bounties and remote jobs.")
console = Console()

KindChoice = Literal["bounty", "job"]
StatusChoice = Literal["new", "shortlisted", "in_progress", "submitted", "won", "lost"]


def _load_cfg_or_exit(config_path: Optional[Path]) -> AppConfig:
    try:
        if config_path is not None:
            return load_config(config_path, require_exists=True)
        return load_config(Path("config.yaml"), require_exists=False)
    except Exception as exc:
        console.print(f"[red]Config error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=1)


@app.command()
def scan(
    config_path: Optional[Path] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Override SQLite database path"),
    report_path: Optional[Path] = typer.Option(None, "--report", help="Local JSON evidence report; compares the previous scan"),
) -> None:
    """Scan enabled bounty and remote job sources and store them idempotently."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()
    gitpay_allowed = cfg.sources.gitpay.enabled and cfg.sources.gitpay.payout_ready
    db.requalify(cfg.filters, gitpay_allowed=gitpay_allowed)

    fetched: list[Opportunity] = []
    errors: list[str] = []
    if cfg.sources.github_bounty.enabled:
        gh = GitHubBountyHunter(
            labels=cfg.sources.github_bounty.labels,
            per_page=cfg.sources.github_bounty.per_page,
            queries=cfg.sources.github_bounty.queries,
            max_pages=cfg.sources.github_bounty.max_pages,
        )
        github_items = gh.fetch()
        console.print(f"Discovered via {escape(gh.source_name)}: {len(github_items)}")
        fetched.extend(github_items)
        errors.extend(gh.errors)

    if cfg.sources.opire_board.enabled:
        board = OpireBoardHunter(limit=cfg.sources.opire_board.limit)
        board_items = board.fetch()
        console.print(f"Discovered via {escape(board.source_name)}: {len(board_items)}")
        fetched.extend(board_items)
        errors.extend(board.errors)

    if cfg.sources.issuehunt.enabled:
        issuehunt = IssueHuntHunter(
            limit=cfg.sources.issuehunt.limit,
            min_bounty_usd=cfg.filters.min_bounty_usd,
        )
        issuehunt_items = issuehunt.fetch()
        console.print(f"Discovered via {escape(issuehunt.source_name)}: {len(issuehunt_items)}")
        fetched.extend(issuehunt_items)
        errors.extend(issuehunt.errors)

    if cfg.sources.superteam_earn.enabled:
        superteam = SuperteamEarnHunter(
            limit=cfg.sources.superteam_earn.limit,
            target_stacks=cfg.filters.target_stacks,
        )
        superteam_items = superteam.fetch()
        console.print(f"Discovered via {escape(superteam.source_name)}: {len(superteam_items)}")
        fetched.extend(superteam_items)
        errors.extend(superteam.errors)

    if cfg.sources.remote_job.enabled:
        rj = RemoteJobHunter(
            providers=cfg.sources.remote_job.providers,
            limit_per_provider=cfg.sources.remote_job.limit_per_provider,
        )
        remote_items = rj.fetch()
        remote_counts = Counter(opp.source for opp in remote_items)
        if 'jobicy' in cfg.sources.remote_job.providers:
            remote_counts.setdefault('jobicy', 0)
        for source, count in sorted(remote_counts.items()):
            console.print(f"Discovered via {escape(source)}: {count}")
        fetched.extend(remote_items)
        errors.extend(rj.errors)

    gitpay_keys: set[tuple[str, str]] = set()
    gitpay_item_ids: set[int] = set()
    gitpay_rechecks_limited = False
    if cfg.sources.gitpay.enabled:
        gitpay = GitpayHunter(
            limit=cfg.sources.gitpay.limit, max_pages=cfg.sources.gitpay.max_pages,
            payout_ready=cfg.sources.gitpay.payout_ready,
        )
        gitpay_items = gitpay.fetch()
        gitpay_rechecks_limited = gitpay.rate_limited
        gitpay_keys = {(opp.source, opp.external_id) for opp in gitpay_items}
        gitpay_item_ids = {id(opp) for opp in gitpay_items}
        console.print(f"Discovered via {gitpay.source_name}: {len(gitpay_items)}")
        fetched.extend(gitpay_items)
        errors.extend(gitpay.errors)

    # Keep one canonical GitHub record when multiple discovery boards list it.
    unique_fetched: dict[tuple[str, str], Opportunity] = {}
    gitpay_candidates: dict[tuple[str, str], list[Opportunity]] = {}
    for opportunity in fetched:
        key = (opportunity.source, opportunity.external_id)
        if key in gitpay_keys:
            gitpay_candidates.setdefault(key, []).append(opportunity)
        else:
            unique_fetched[key] = opportunity
    fetched = [qualify(verify_token_reward(extract_evidence(opp)), cfg.filters) for opp in unique_fetched.values()]
    # Check each offer independently and prefer a qualifying record for the issue.
    for candidates in gitpay_candidates.values():
        qualified = [
            (qualify(verify_token_reward(extract_evidence(opp)), cfg.filters), id(opp) in gitpay_item_ids)
            for opp in candidates
        ]
        best, _ = max(qualified, key=lambda item: (
            item[0].category == 'action_now', item[1], item[0].reward_usd or 0, item[0].raw_json,
        ))
        fetched.append(best)
    # Check every preliminarily actionable issue, including previously notified
    # records. A search result alone cannot establish an unclaimed task slot.
    availability_verified_keys: set[tuple[str, str]] = set()
    for index, opp in enumerate(fetched):
        if opp.category != 'action_now' or not opp.url.startswith('https://github.com/'):
            continue
        try:
            if stored_listing(opp) is not None and gitpay_rechecks_limited:
                raise ValueError('Gitpay verification deferred after rate limit')
            fetched[index] = qualify(verify_token_reward(
                refresh_github_opportunity(opp, check_availability=True)
            ), cfg.filters)
            availability_verified_keys.add((fetched[index].source, fetched[index].external_id))
        except ValueError as exc:
            detail = str(exc)
            if isinstance(exc, GitHubVerificationError) and exc.status_code is not None:
                detail = f'HTTP {exc.status_code} · {detail}'
                if stored_listing(opp) is not None and exc.status_code in {403, 429}:
                    gitpay_rechecks_limited = True
            errors.append(f'Xác minh task · {detail} · {opp.url}')
            fetched[index] = opp.model_copy(update={
                'category': 'review_needed', 'source_state': 'unknown', 'verified_at': None,
                'classification_reasons': [str(exc)],
            })
    _, _ = db.upsert_opportunities(fetched)
    db.requalify(
        cfg.filters, gitpay_allowed=gitpay_allowed,
        gitpay_scan_keys=gitpay_keys,
    )
    notifier = Notifier(
        filters=cfg.filters,
        telegram_enabled=cfg.notifier.telegram_enabled,
        discord_enabled=cfg.notifier.discord_enabled,
    )
    fetched_keys = {(opp.source, opp.external_id) for opp in fetched}
    unnotified: list[Opportunity] = []
    for opp in db.get_unnotified_opportunities():
        if (opp.source, opp.external_id) not in fetched_keys:
            continue
        gitpay_backed = stored_listing(opp) is not None
        try:
            if gitpay_backed and gitpay_rechecks_limited:
                raise ValueError('Gitpay verification deferred after rate limit')
            if opp.url.startswith("https://github.com/") and (opp.source, opp.external_id) not in availability_verified_keys:
                opp = refresh_github_opportunity(opp, check_availability=True)
            opp = qualify(verify_token_reward(opp), cfg.filters)
        except ValueError as exc:
            detail = str(exc)
            if isinstance(exc, GitHubVerificationError) and exc.status_code is not None:
                detail = f"HTTP {exc.status_code} · {detail}"
                if gitpay_backed and exc.status_code in {403, 429}:
                    gitpay_rechecks_limited = True
            errors.append(f"Xác minh task · {detail} · {opp.url}")
            opp.category = "review_needed"
            opp.source_state = "unknown"
            opp.verified_at = None
            opp.classification_reasons = [str(exc)]
        db.upsert_opportunities([opp])
        if opp.category == "action_now":
            unnotified.append(opp)
    alerts_sent = notifier.notify(unnotified)
    if alerts_sent > 0:
        notified_ids = notifier.notified_ids
        db.mark_notified(notified_ids)
    current_candidates = [
        opp for opp in db.list_opportunities(category="all", limit=1000000)
        if (opp.source, opp.external_id) in fetched_keys
    ]
    kept_count = sum(opp.category == "action_now" for opp in current_candidates)
    rejection_reasons = Counter(
        reason for opp in current_candidates if opp.category != "action_now"
        for reason in set(opp.classification_reasons)
    )
    devpool_leads = []
    if cfg.sources.devpool.enabled:
        devpool = DevPoolHunter(filters=cfg.filters, limit=cfg.sources.devpool.limit)
        devpool_leads = devpool.fetch()
        console.print(f"Discovered via {devpool.source_name}: {len(devpool_leads)} for manual review")
        errors.extend(devpool.errors)
    if report_path is None:
        report_path = Path(str(db_path or cfg.database.path) + '.scan.json')
    if isinstance(report_path, Path):
        report = write_scan_report(
            report_path, current_candidates, devpool_leads=devpool_leads,
            enabled_sources=[name for name, source in cfg.sources.model_dump().items() if source['enabled']],
            source_errors=errors,
        )
        leads = research_leads(report['candidates'])
        job_leads = hourly_job_leads(current_candidates, cfg.filters)
        console.print(f"Evidence report: {escape(str(report_path))} | New/changed: {report['new_or_changed']} | Unchanged: {report['unchanged']}")
        console.print(f"Hourly job leads for manual review: {len(job_leads)}")
        for opp in job_leads[:10]:
            console.print(f"  ${opp.hourly_usd:.2f}/hr · {escape(opp.title)} · {escape(opp.category)}")
            console.print(f"    Verify: {escape('; '.join(opp.classification_reasons))} · {escape(opp.url)}")
        console.print(f"Paid research leads (verification required): {len(leads)}")
        for row in leads[:10]:
            price = f" · {escape(row['advertised_price'])}" if 'advertised_price' in row else ''
            console.print(f"  {escape(row['title'])}{price} · {escape(row['url'])}")
            console.print(f"    Verify: {escape('; '.join(row['reasons']))}")
    removed_count = db.prune_non_actionable()
    filtered_count = len(fetched) - kept_count
    sources_enabled = any((
        cfg.sources.github_bounty.enabled,
        cfg.sources.remote_job.enabled,
        cfg.sources.opire_board.enabled,
        cfg.sources.issuehunt.enabled,
        cfg.sources.superteam_earn.enabled,
        cfg.sources.gitpay.enabled,
    ))
    if sources_enabled and (not unnotified or errors):
        if notifier.notify_scan_status(
            fetched_count=len(fetched),
            eligible_count=kept_count,
            new_count=len(unnotified),
            scan_errors=errors,
        ):
            console.print("Telegram scan status sent (silent).")
    errors.extend(notifier.errors)

    for err in errors:
        console.print(f"[yellow]Warning:[/yellow] {escape(err)}")
    if rejection_reasons:
        console.print("Top rejection reasons (counts may overlap):")
        for reason, count in sorted(rejection_reasons.items(), key=lambda item: (-item[1], item[0]))[:8]:
            console.print(f"  {count} · {escape(reason)}")
    console.print(
        f"[green]Scan complete.[/green] Fetched: {len(fetched)} | Eligible: {kept_count} | "
        f"Filtered: {filtered_count} | Removed: {removed_count} | Alerts: {alerts_sent}"
    )


@app.command("funded")
def list_funded_candidates(
    config_path: Optional[Path] = typer.Option(None, "--config", "-c"),
) -> None:
    """Show open IssueHunt tasks with published funding pools for manual review."""
    cfg = _load_cfg_or_exit(config_path)
    hunter = IssueHuntHunter(limit=cfg.sources.issuehunt.limit, min_bounty_usd=cfg.filters.min_bounty_usd)
    candidates = hunter.fetch_funded_candidates()
    for candidate in candidates:
        cost = "Upfront cost unknown" if candidate.upfront_cost is None else "No upfront cost stated"
        title = candidate.title.encode(console.encoding, errors="replace").decode(console.encoding)
        console.print(f"[bold]Pool ${candidate.funding_pool_usd:.2f}[/bold] - {escape(title)} - {cost}")
        console.print(escape(candidate.url))
    console.print(f"IssueHunt funded candidates for manual review: {len(candidates)}")
    for error in hunter.errors:
        console.print(f"[yellow]Warning:[/yellow] {escape(error)}")


@app.command("list")
def list_opportunities(
    category: Literal["action_now", "hidden_application", "review_needed", "closed_or_expired", "all"] = typer.Option("action_now", "--category", help="Qualification group; all includes every group"),
    show_hidden: bool = typer.Option(False, "--show-hidden", help="Also show application/interview jobs"),
    kind: Optional[KindChoice] = typer.Option(None, "--kind", "-k", help="Filter by kind: bounty or job"),
    status: Optional[StatusChoice] = typer.Option(None, "--status", "-s", help="Filter by status"),
    limit: int = typer.Option(20, "--limit", "-n", min=1, help="Max rows to display"),
    config_path: Optional[Path] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Override SQLite database path"),
) -> None:
    """List stored opportunities from SQLite."""
    cfg = _load_cfg_or_exit(config_path)
    target_db = Path(db_path) if db_path is not None else Path(cfg.database.path)
    if not target_db.exists():
        console.print("[yellow]No database found. Run 'earn-radar scan' first.[/yellow]")
        return

    db = Database(target_db)
    db.migrate()
    db.requalify(cfg.filters, gitpay_allowed=cfg.sources.gitpay.enabled and cfg.sources.gitpay.payout_ready)

    rows = db.list_opportunities(kind=kind, status=status, limit=limit, category=category, show_hidden=show_hidden)
    if not rows:
        console.print("[yellow]No opportunities found.[/yellow]")
        return

    table = Table(title=f"Opportunities ({len(rows)})")
    table.add_column("ID", style="cyan", justify="right")
    table.add_column("Kind", style="magenta")
    table.add_column("Source")
    table.add_column("Reward/Rate", justify="right")
    table.add_column("Title", overflow="fold")
    table.add_column("Status", style="green")
    table.add_column("Category / Reasons", overflow="fold")

    for opp in rows:
        gitpay_listing = stored_listing(opp)
        rate = (
            f"${opp.reward_usd:g}"
            if opp.reward_usd is not None
            else (f"${opp.hourly_usd:g}/hr" if opp.hourly_usd is not None else "-")
        )
        try:
            raw_payload = json.loads(opp.raw_json)
        except (ValueError, TypeError):
            raw_payload = {}
        issuehunt_pool = isinstance(raw_payload, dict) and isinstance(raw_payload.get("issuehunt"), dict) and raw_payload["issuehunt"].get("share_confirmed") is not True
        superteam_pool = isinstance(raw_payload, dict) and isinstance(raw_payload.get("superteam_earn"), dict) and raw_payload["superteam_earn"].get("share_confirmed") is not True
        unresolved_pool = issuehunt_pool or superteam_pool
        if issuehunt_pool and opp.funding_pool_usd is not None:
            rate = f"Pool ${opp.funding_pool_usd:.2f}; share TBD"
        elif superteam_pool:
            structured_pool = raw_payload.get("reward_pool") if isinstance(raw_payload, dict) else None
            token = raw_payload.get("token", "") if isinstance(raw_payload, dict) else ""
            try:
                pool_value = float(structured_pool)
                valid_pool = math.isfinite(pool_value) and pool_value > 0
            except (TypeError, ValueError):
                valid_pool = False
                pool_value = 0.0
            rate = f"Prize pool {pool_value:g} {token}; payout TBD" if valid_pool else "Prize pool unknown; payout TBD"
        if opp.payout_type == 'token':
            if not unresolved_pool:
                rate = f'{opp.reward_amount:g} {opp.currency}' if opp.reward_amount is not None else opp.currency
                if opp.reward_usd is not None:
                    rate += f' (~${opp.reward_usd:.2f})'
        if gitpay_listing is not None and opp.reward_usd is not None:
            rate = f'${opp.reward_usd:.2f}'
        table.add_row(
            str(opp.id or ""),
            opp.kind,
            'Gitpay' if gitpay_listing is not None else opp.source,
            rate,
            escape(opp.title[:80]),
            opp.status,
            escape(f"{opp.category}: {', '.join(opp.classification_reasons)}"),
        )
    console.print(table)


@app.command("prep-bounty")
def cmd_prep_bounty(
    opp_id: int = typer.Argument(..., help="Opportunity ID"),
    workspaces_dir: Path = typer.Option(Path("workspaces"), "--workspaces", help="Workspaces directory"),
    no_clone: bool = typer.Option(False, "--no-clone", help="Skip git shallow clone"),
    config_path: Optional[Path] = typer.Option(None, "--config", "-c"),
    db_path: Optional[Path] = typer.Option(None, "--db"),
) -> None:
    """Create workspace, shallow clone repo, and generate ACTION_PLAN.md."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()
    opp = db.get_opportunity(opp_id)
    if opp is None:
        console.print(f"[red]Opportunity {opp_id} not found.[/red]")
        raise typer.Exit(code=1)
    try:
        plan_path = prep_bounty(
            opp, workspaces_dir=workspaces_dir, clone=not no_clone, filters=cfg.filters,
            gitpay_allowed=cfg.sources.gitpay.enabled and cfg.sources.gitpay.payout_ready,
        )
    except ValueError as exc:
        console.print(f"[red]Cannot prepare:[/red] {escape(str(exc))}")
        raise typer.Exit(code=1)
    console.print(f"[green]Prepared bounty workspace:[/green] {escape(str(plan_path))}")


@app.command("draft-proposal")
def cmd_draft_proposal(
    opp_id: int = typer.Argument(..., help="Opportunity ID"),
    profile_path: Path = typer.Option(Path("my_profile.yaml"), "--profile", "-p"),
    config_path: Optional[Path] = typer.Option(None, "--config", "-c"),
    db_path: Optional[Path] = typer.Option(None, "--db"),
) -> None:
    """Draft a concise (<150 words) technical proposal for a job."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()
    opp = db.get_opportunity(opp_id)
    if opp is None:
        console.print(f"[red]Opportunity {opp_id} not found.[/red]")
        raise typer.Exit(code=1)
    typer.echo(draft_proposal(opp, profile_path=profile_path))


@app.command("log-time")
def cmd_log_time(
    opp_id: int = typer.Argument(..., help="Opportunity ID"),
    hours: float = typer.Option(..., "--hours", "-h", min=0.01, help="Hours spent"),
    notes: str = typer.Option("", "--notes", help="Optional notes"),
    config_path: Optional[Path] = typer.Option(None, "--config", "-c"),
    db_path: Optional[Path] = typer.Option(None, "--db"),
) -> None:
    """Log hours worked on an opportunity."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()
    if db.get_opportunity(opp_id) is None:
        console.print(f"[red]Opportunity {opp_id} not found.[/red]")
        raise typer.Exit(code=1)
    db.log_time(opp_id, hours, notes)
    console.print(f"[green]Logged {hours:.2f}h for opportunity {opp_id}.[/green]")


@app.command("mark-paid")
def cmd_mark_paid(
    opp_id: int = typer.Argument(..., help="Opportunity ID"),
    usd: float = typer.Option(..., "--usd", "-u", min=0.01, help="Amount earned in USD"),
    config_path: Optional[Path] = typer.Option(None, "--config", "-c"),
    db_path: Optional[Path] = typer.Option(None, "--db"),
) -> None:
    """Mark an opportunity as won and record USD earned."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()
    if db.get_opportunity(opp_id) is None:
        console.print(f"[red]Opportunity {opp_id} not found.[/red]")
        raise typer.Exit(code=1)
    db.mark_paid(opp_id, usd)
    console.print(f"[green]Marked opportunity {opp_id} as won (${usd:.2f}).[/green]")


@app.command("status")
def cmd_status(
    opp_id: int = typer.Argument(..., help="Opportunity ID"),
    status: StatusChoice = typer.Argument(
        ...,
        help="New status: new|shortlisted|in_progress|submitted|won|lost",
    ),
    config_path: Optional[Path] = typer.Option(None, "--config", "-c"),
    db_path: Optional[Path] = typer.Option(None, "--db"),
) -> None:
    """Update the lifecycle status of an opportunity."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()
    try:
        updated = db.update_status(opp_id, status)
    except ValueError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(code=1)
    if not updated:
        console.print(f"[red]Opportunity {opp_id} not found.[/red]")
        raise typer.Exit(code=1)
    console.print(f"[green]Updated opportunity {opp_id} status to {status}.[/green]")


@app.command("stats")
def cmd_stats(
    config_path: Optional[Path] = typer.Option(None, "--config", "-c"),
    db_path: Optional[Path] = typer.Option(None, "--db"),
) -> None:
    """Show earnings, win rate, and effective USD/hour per source."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()
    rows = db.get_stats()
    if not rows:
        console.print("[yellow]No data yet.[/yellow]")
        return

    table = Table(title="Earnings & Effectiveness by Source")
    table.add_column("Source", style="cyan")
    table.add_column("Total", justify="right")
    table.add_column("Won", justify="right")
    table.add_column("Hours", justify="right")
    table.add_column("Earned (USD)", justify="right", style="green")
    table.add_column("Effective $/hr", justify="right", style="magenta")

    for r in rows:
        hours = float(r["total_hours"] or 0.0)
        earned = float(r["total_earned"] or 0.0)
        eff = f"${earned / hours:.2f}" if hours > 0 else "-"
        table.add_row(
            str(r["source"]),
            str(r["total_opps"]),
            str(r["won_count"]),
            f"{hours:.2f}",
            f"${earned:.2f}",
            eff,
        )
    console.print(table)


if __name__ == "__main__":
    app()
