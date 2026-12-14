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
- Qualification requires confirmed bounty payout of at least $5 or hourly pay of at least $5/hour, a matching configured target stack, explicit deliverable, acceptance and submission terms, verified open status, and clear evidence of no upfront cost.
- Job feeds count only explicit hourly pay; for a stated range, the lower rate is used. Annual or ambiguous salaries do not qualify as hourly pay. The `remote_job` source is disabled in `config.yaml`; when enabled, listings with required or unknown application/interview steps stay in `hidden_application`.
- `earn-radar prep-bounty <id>` — Create a workspace, shallow-clone the target repo, and generate `ACTION_PLAN.md`.
- `earn-radar draft-proposal <id>` — Draft a <150-word technical proposal using `my_profile.yaml`.
- `earn-radar log-time <id> --hours 2.5` — Log hours worked.
- `earn-radar mark-paid <id> --usd 150` — Mark as won and record USD earned.
- `earn-radar stats` — Show win rate and effective USD/hour per source.

## Token bounties

Fixed token bounties use a small, fixed allowlist: BTC, ETH, BNB, XRP, SOL, TRX, DOGE, ADA, LINK and LTC, plus USDT, USDC, DAI, PYUSD, USDS and FDUSD. This is a popular-asset selection, not a continuously changing market-cap ranking. Unknown tickers and contract-specific variants stay in `review_needed`.

The published token quantity must convert to at least $5 using a CoinGecko quote at most 15 minutes old. The liquidity screen uses 24-hour volume of at least $100,000 and 1,000 times the bounty value; volume is a proxy, not a guaranteed execution price. API failures, stale quotes, testnet tokens, required gas/deposits/staking or unclear terms stay in review. Existing explicit USD/USDC/USDT fixed-price behavior remains supported; other allowlisted assets use market verification. Hourly token amounts remain for review. Alerts show the original quantity, estimated USD value and quote time.

## Scheduled scans and notification history

When no new qualifying task is waiting for notification, the scan sends one silent Telegram status (`disable_notification: true`). It distinguishes empty source results, fetched opportunities that need review or were already notified, and source or verification errors. Status messages are excluded from opportunity alert counts and do not mark tasks as notified. Telegram must be enabled with credentials and at least one source enabled.

The main-branch workflow serializes scans and restores SQLite history from GitHub Actions cache before scanning. Each run saves a new cache snapshot, including successful notification timestamps, so later runs update existing opportunities and skip delivered alerts. Re-running the same workflow attempt also saves a distinct snapshot. PR CI runs tests without sending notifications.

The cache is scoped to main and can expire or be evicted by GitHub. A cache miss is explicitly logged and starts new history; cache storage is not a permanent database or an exactly-once delivery guarantee. Local SQLite is separate from the Actions database. Never commit database files or credentials.

## Tests

```bash
pytest -v
```
