# earn-radar

A Python CLI to find confirmed paid async tasks and qualifying hourly work, dispatch alerts without score-based ranking, prepare verified GitHub bounty workspaces, and track earnings in SQLite.

## Quickstart

```bash
pip install -e ".[dev]"
cp .env.example .env
earn-radar scan
earn-radar list --kind bounty --limit 10
```

## Key Commands

- `earn-radar scan` — Fetch sources, classify opportunities, store them idempotently, and alert only for confirmed actionable work.
- `earn-radar list` — Show actionable work by default. Use `--category review_needed`, `--category closed_or_expired`, `--category all`, or `--show-hidden` to inspect other groups.
- Qualification requires confirmed bounty payout of at least $5 or hourly pay of at least $5/hour, matching a configured target stack, an explicit deliverable, acceptance and submission terms, verified open status, and clear evidence of no upfront cost.
- `earn-radar prep-bounty <id>` — Create a workspace, shallow-clone the target repo, and generate `ACTION_PLAN.md`.
- `earn-radar draft-proposal <id>` — Draft a <150-word technical proposal using `my_profile.yaml`.
- `earn-radar log-time <id> --hours 2.5` — Log hours worked.
- `earn-radar mark-paid <id> --usd 150` — Mark as won and record USD earned.
- `earn-radar stats` — Show win rate and effective USD/hour per source.

## Scheduled scans and notification history

The main-branch workflow serializes scans and restores SQLite history from GitHub Actions cache before scanning. Each run saves a new cache snapshot, including successful notification timestamps, so later runs update existing opportunities and skip delivered alerts. Re-running the same workflow attempt also saves a distinct snapshot. PR CI runs tests without sending notifications.

The cache is scoped to main and can expire or be evicted by GitHub. A cache miss is explicitly logged and starts new history; cache storage is not a permanent database or an exactly-once delivery guarantee. Local SQLite is separate from the Actions database. Never commit database files or credentials.

## Tests

```bash
pytest -v
```
