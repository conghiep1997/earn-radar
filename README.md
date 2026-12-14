# earn-radar

A Python CLI to hunt >= $5/hr open-source bounties & remote/freelance jobs, score opportunities (0–100), dispatch Telegram/Discord alerts, prepare bounty workspaces, draft concise proposals, and track effective hourly earnings in SQLite.

## Quickstart

```bash
pip install -e ".[dev]"
cp .env.example .env
earn-radar scan
earn-radar list --kind bounty --limit 10
```

## Key Commands

- `earn-radar scan` — Fetch bounties & remote jobs, score (0–100), upsert idempotently into SQLite, and notify if `priority_score >= 80`.
- `earn-radar list` — List stored opportunities (`--kind`, `--status`, `--limit`).
- `earn-radar prep-bounty <id>` — Create a workspace, shallow-clone the target repo, and generate `ACTION_PLAN.md`.
- `earn-radar draft-proposal <id>` — Draft a <150-word technical proposal using `my_profile.yaml`.
- `earn-radar log-time <id> --hours 2.5` — Log hours worked.
- `earn-radar mark-paid <id> --usd 150` — Mark as won and record USD earned.
- `earn-radar stats` — Show win rate and effective USD/hour per source.

## Tests

```bash
pytest -v
```
