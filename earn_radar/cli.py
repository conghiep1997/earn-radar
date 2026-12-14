"""Typer CLI entrypoint for earn-radar."""

from __future__ import annotations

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
from earn_radar.hunters.github_bounty_hunter import GitHubBountyHunter, refresh_github_opportunity
from earn_radar.hunters.remote_job_hunter import RemoteJobHunter
from earn_radar.notifier.dispatcher import Notifier
from earn_radar.qualification import extract_evidence, qualify
from earn_radar.token_market import verify_token_reward

app = typer.Typer(help="earn-radar: Hunt >=5 USD/hr bounties & remote jobs.")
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
) -> None:
    """Scan enabled bounty and remote job sources and store them idempotently."""
    cfg = _load_cfg_or_exit(config_path)
    db = Database(db_path or cfg.database.path)
    db.migrate()

    fetched: list[Opportunity] = []
    errors: list[str] = []
    if cfg.sources.github_bounty.enabled:
        gh = GitHubBountyHunter(
            labels=cfg.sources.github_bounty.labels,
            per_page=cfg.sources.github_bounty.per_page,
        )
        fetched.extend(gh.fetch())
        errors.extend(gh.errors)

    if cfg.sources.remote_job.enabled:
        rj = RemoteJobHunter(
            providers=cfg.sources.remote_job.providers,
            limit_per_provider=cfg.sources.remote_job.limit_per_provider,
        )
        fetched.extend(rj.fetch())
        errors.extend(rj.errors)

    fetched = [qualify(verify_token_reward(extract_evidence(opp)), cfg.filters) for opp in fetched]
    inserted, updated = db.upsert_opportunities(fetched)

    notifier = Notifier(
        filters=cfg.filters,
        telegram_enabled=cfg.notifier.telegram_enabled,
        discord_enabled=cfg.notifier.discord_enabled,
    )
    fetched_keys = {(opp.source, opp.external_id) for opp in fetched}
    unnotified: list[Opportunity] = []
    verification_errors = 0
    for opp in db.get_unnotified_opportunities():
        if (opp.source, opp.external_id) not in fetched_keys:
            continue
        try:
            if opp.url.startswith("https://github.com/"):
                opp = refresh_github_opportunity(opp)
            opp = qualify(verify_token_reward(opp), cfg.filters)
        except ValueError as exc:
            verification_errors += 1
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
    if not unnotified and (cfg.sources.github_bounty.enabled or cfg.sources.remote_job.enabled):
        if notifier.notify_scan_status(fetched_count=len(fetched), source_errors=len(errors) + verification_errors):
            console.print("Telegram scan status sent (silent).")
    errors.extend(notifier.errors)

    stored = [db.get_opportunity(opp.id) for opp in db.list_opportunities(category="all", limit=1000000)
              if (opp.source, opp.external_id) in fetched_keys]
    for category, count in sorted(Counter(opp.category for opp in stored if opp is not None).items()):
        console.print(f"{category}: {count}")
    for reason, count in sorted(Counter(reason for opp in stored if opp is not None for reason in opp.classification_reasons).items()):
        console.print(f"  {escape(reason)}: {count}")

    for err in errors:
        console.print(f"[yellow]Warning:[/yellow] {escape(err)}")
    console.print(
        f"[green]Scan complete.[/green] Fetched: {len(fetched)} | Inserted: {inserted} | Updated: {updated} | Alerts: {alerts_sent}"
    )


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
    db.requalify(cfg.filters)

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
        rate = (
            f"${opp.reward_usd:.0f}"
            if opp.reward_usd is not None
            else (f"${opp.hourly_usd:.0f}/hr" if opp.hourly_usd is not None else "-")
        )
        if opp.payout_type == 'token':
            rate = f'{opp.reward_amount:g} {opp.currency}' if opp.reward_amount is not None else opp.currency
            if opp.reward_usd is not None:
                rate += f' (~${opp.reward_usd:.2f})'
        table.add_row(
            str(opp.id or ""),
            opp.kind,
            opp.source,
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
        plan_path = prep_bounty(opp, workspaces_dir=workspaces_dir, clone=not no_clone, filters=cfg.filters)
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
