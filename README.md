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
- Every scan preserves candidate evidence in `<database>.scan.json` (gitignored), reports new/changed versus unchanged discoveries, and shows paid research leads with their unresolved checks. Use `--report <path>` to choose the report location. Research leads are not confirmed assignments and never bypass alert qualification. Source checks still run so changed rewards and newly available work can be detected.
- `earn-radar list` — Show actionable work by default. Use `--category review_needed`, `--category closed_or_expired`, `--category all`, or `--show-hidden` to inspect other groups.
- `earn-radar funded` — Check open IssueHunt tasks for manual review. Shows the published funding pool and GitHub link. Skips archived, disabled or private repositories and tasks with a known upfront cost.
- Qualification requires confirmed bounty payout of at least $1 or hourly pay of at least $5/hour, a matching configured target stack, explicit deliverable, acceptance and submission terms, verified open status, and clear evidence of no upfront cost.
- Job feeds count only explicit hourly pay; for a stated range, the lower rate is used. Annual or ambiguous salaries do not qualify as hourly pay. The `remote_job` source is disabled in `config.yaml`; when enabled, listings with required or unknown application/interview steps stay in `hidden_application`.
- `earn-radar prep-bounty <id>` — Create a workspace, shallow-clone the target repo, and generate `ACTION_PLAN.md`.
- `earn-radar draft-proposal <id>` — Draft a <150-word technical proposal using `my_profile.yaml`.
- `earn-radar log-time <id> --hours 2.5` — Log hours worked.
- `earn-radar mark-paid <id> --usd 150` — Mark as won and record USD earned.
- `earn-radar stats` — Show win rate and effective USD/hour per source.

## Discovery sources

The repository's `config.yaml` enables Gitpay discovery. Configurations without a Gitpay section leave it disabled. The Explore adapter checks listing details and the canonical GitHub issue independently. Funding requires matching USD settlements, and the alert threshold applies to the contributor's documented 92% share. `sources.gitpay.payout_ready` defaults to `false`, which blocks Gitpay-backed alerts and workspace preparation. Set it only after confirming an active, usable payout method for the account. Gitpay-linked tasks are checked again before alerting and preparing a workspace.

`config.yaml` enables GitHub issue search, Opire's public bounty board, and IssueHunt's funded-issue board. The configured GitHub queries cover bounty text for Python, TypeScript, JavaScript and n8n, USD and stablecoin payouts, and Algora/Opire references. The `labels` setting is available for additional discovery and is empty in the supplied configuration. Search excludes issues with the `paid` label. Text queries run before any configured labels on each page. Results are ordered by recent updates so older tasks with renewed activity can be discovered. Funding and eligibility require evidence from the original issue or payout provider. Scan output reports the most common rejection reasons. A candidate can count toward multiple reasons.

Each GitHub query fetches up to `per_page × max_pages` rows (default 50 × 2), bounded by GitHub's 1,000-result search cap. The scanner visits the first page of each query before requesting deeper pages. Targeted Python, TypeScript, and JavaScript queries exclude issues that GitHub Search sees as linked to a PR. Duplicate issue IDs across queries are merged and malformed rows are skipped while usable rows on the same page are retained. HTTP 403/429 ends GitHub Search for that scan and keeps results already fetched. Use `GITHUB_TOKEN` for the higher authenticated [search rate limit](https://docs.github.com/en/rest/search/search#rate-limit).

DevPool reads its public priced-task feed in order of most recent updates. `sources.devpool.limit` sets how many GitHub issues the scanner rechecks per run (20 in `config.yaml`). Each research lead needs a current price label, an open and unassigned issue that accepts contributions, and a matching stack. The JSON report records the original issue, the `advertised_price`, and the remaining payout checks. DevPool uses wallet settlement and requires further verification of the payout asset and contributor costs. [Feed documentation](https://github.com/devpool-directory/devpool-directory/blob/development/README.md) · [Contributor terms](https://ubiquitydao.notion.site/Join-the-DevPool-today-09442957f2cf4eb3a37d6d0b98143b7a)

The Opire board supplies up to 20 canonical GitHub issue links per scan. Each original issue is fetched again for its current state and terms; board amounts and availability are never copied as confirmed evidence. The canonical GitHub issue ID is shared across sources to update one record and prevent missed or duplicate alerts. Verification stops on GitHub rate limits. Closed upstream issues remain closed even if still advertised by the board. Unreadable/changed pages and failed issue verification produce scan warnings. Opire payments are arranged by bounty creators after acceptance, so a listing is not proof of escrow or payment.

IssueHunt supplies up to 20 funded issue candidates per scan. The board's USD amount is a funding pool, not an individual payout: IssueHunt terms allow the maintainer to determine the contributor share. Listings without a confirmed individual payout are filtered out rather than added to the opportunity list. Each issue is refreshed from GitHub first; closed and below-$1 listings are skipped. Configure `sources.issuehunt.enabled` and `limit` to adjust discovery.

Superteam Earn supplies up to 20 currently open development bounties from its public listings API. The site defines bounties as competitive submissions, so its reward amount and rank prizes are treated as a contest pool, not guaranteed individual pay. Competitive pools and entries missing a matching configured stack, current deadline, confirmed individual payout or evidence of no upfront cost are filtered out before they enter the opportunity list. Configure `sources.superteam_earn.enabled` and `limit` to adjust discovery.

## Actionable-only opportunity list

Scans keep only `action_now` opportunities that pass every configured qualification check. Unstarted rows that become ineligible are removed from SQLite, including the old `review_needed`, hidden-application and closed rows; records with a non-new work status or logged time are retained. The scan summary reports how many items were fetched, kept, filtered and removed. No priority score affects this filter.

Scan output reports discoveries by source before canonical issue records are merged. All bounty sources still pass the same $1, full-stack matching, open-state and no-upfront-cost checks. Configure `sources.github_bounty.queries`, `max_pages`, `per_page`, and the `sources.opire_board`, `sources.issuehunt`, and `sources.superteam_earn` `enabled` and `limit` settings to adjust discovery. Remote hiring feeds remain separately configurable.

## Token bounties

Token bounties, including USDT and USDC, use a small, fixed allowlist: BTC, ETH, BNB, XRP, SOL, TRX, DOGE, ADA, LINK and LTC, plus USDT, USDC, DAI, PYUSD, USDS and FDUSD. Every token payout requires a fresh USD quote and verified liquidity before it can qualify. This is a popular-asset selection, not a continuously changing market-cap ranking. Unknown tickers and contract-specific variants stay in `review_needed`.

The published token quantity must convert to at least $1 using a CoinGecko quote at most 15 minutes old. The liquidity screen uses 24-hour volume of at least $100,000 and 1,000 times the bounty value; volume is a proxy, not a guaranteed execution price. API failures, stale quotes, testnet tokens, required gas/deposits/staking or unclear terms stay in review. USDC and USDT amounts, including dollar-prefixed listings, use the same market verification as other allowlisted assets. Hourly token amounts remain for review. Alerts show the original quantity, estimated USD value and quote time.

## Scheduled scans and notification history

When no new qualifying task is waiting for notification, the scan sends one short, silent Telegram status (`disable_notification: true`), such as “earn-radar: Chưa tìm thấy task mới.” The message remains visible in chat without an alert sound. Scan errors are called out briefly. Status messages are excluded from opportunity alert counts and do not mark tasks as notified. Telegram must be enabled with credentials and at least one source enabled.

The main-branch workflow serializes scans and restores SQLite history from GitHub Actions cache before scanning. Each run saves a new cache snapshot, including successful notification timestamps, so later runs update existing opportunities and skip delivered alerts. Re-running the same workflow attempt also saves a distinct snapshot. PR CI runs tests without sending notifications.

The cache is scoped to main and can expire or be evicted by GitHub. A cache miss is explicitly logged and starts new history; cache storage is not a permanent database or an exactly-once delivery guarantee. Local SQLite is separate from the Actions database. Never commit database files or credentials.

## Tests

```bash
pytest -v
```
