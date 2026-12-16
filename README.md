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

- `earn-radar scan` — Fetch sources, classify opportunities, store them idempotently, alert only for confirmed actionable work, and show explicit hourly job leads that still need manual review.
- Every scan preserves candidate evidence in `<database>.scan.json` (gitignored), reports new/changed versus unchanged discoveries, and shows paid research leads with their unresolved checks. Use `--report <path>` to choose the report location. Research leads are not confirmed assignments and never bypass alert qualification. Source checks still run so changed rewards and newly available work can be detected.
- `earn-radar list` — Show actionable work by default. Use `--category review_needed`, `--category closed_or_expired`, `--category all`, or `--show-hidden` to inspect other groups.
- `earn-radar funded` — Check open IssueHunt tasks for manual review. Shows the published funding pool and GitHub link. Skips archived, disabled or private repositories and tasks with a known upfront cost.
- There is no default technology, skill-area or minimum-pay restriction: `target_stacks: []` and both pay minimums at zero accept any positive confirmed pay. Qualification requires actionable task details, verified open status, no upfront cost and no interview. Self-service registration is allowed with explicit immediate access to actual work; application forms, approval waits and assessments are insufficient. Optional stack/minimum settings remain available if explicitly requested later.
- Job feeds use the lower rate of an explicit hourly USD range. Listings with required or unknown application or interview steps stay in `hidden_application`. The manual hourly job lead list requires confirmed USD pay and no detected upfront fee, but does not filter by tech stack; an unknown fee still needs review. Leads never trigger alerts. Remotive recommends at most four requests per day. Add it to `sources.remote_job.providers` for scans spaced at least six hours apart. [Remotive API terms](https://github.com/remotive-com/remote-jobs-api#request-rate-limiting)
- `earn-radar prep-bounty <id>` — Create a workspace, shallow-clone the target repo, and generate `ACTION_PLAN.md`.
- `earn-radar draft-proposal <id>` — Draft a <150-word technical proposal using `my_profile.yaml`.
- `earn-radar log-time <id> --hours 2.5` — Log hours worked.
- `earn-radar mark-paid <id> --usd 150` — Mark as won and record USD earned.
- `earn-radar stats` — Show win rate and effective USD/hour per source.

## Discovery sources

The repository's `config.yaml` enables Gitpay discovery. Configurations without a Gitpay section leave it disabled. The Explore adapter checks listing details and the canonical GitHub issue independently. Funding requires matching USD settlements, and the alert threshold applies to the contributor's documented 92% share. `sources.gitpay.payout_ready` defaults to `false`, which blocks Gitpay-backed alerts and workspace preparation. Set it only after confirming an active, usable payout method for the account. Gitpay-linked tasks are checked again before alerting and preparing a workspace.

`config.yaml` enables GitHub issue search, Opire's public bounty board, and IssueHunt's funded-issue board. Configured GitHub text searches cover all languages, documentation, translation, design and paid tasks and exclude assigned issues. Linked PRs remain discoverable; before alerting or preparing work, a current timeline check blocks active claims, incomplete evidence and related open submissions pending scope comparison. An unrelated repository PR is not treated as a duplicate. Separate USD and stablecoin queries retain payout-specific coverage. The `labels` setting is available for additional discovery and is empty in the supplied configuration. Search excludes issues with the `paid` label. Results are ordered by recent updates. Issue text, amount and provider references still require qualification against the issue and payout terms. Scan output reports the most common rejection reasons. A candidate can count toward multiple reasons.

Each GitHub query fetches up to `per_page × max_pages` rows (default 50 × 2), bounded by GitHub's 1,000-result search cap. The scanner visits the first page of each query before requesting deeper pages. Duplicate issue IDs across queries are merged and malformed rows are skipped while usable rows on the same page are retained. HTTP 403/429 ends GitHub Search for that scan and keeps results already fetched. Use `GITHUB_TOKEN` for the higher authenticated [search rate limit](https://docs.github.com/en/rest/search/search#rate-limit).

DevPool checks minimum task details and any explicitly configured stack restriction (none by default) before using the per-scan GitHub verification limit. It then rechecks each issue for a current price label, open state and no assignees. The JSON report records the original issue, the `advertised_price`, and payout checks still to do. DevPool uses wallet settlement and requires further verification of the payout asset and contributor costs. [Feed documentation](https://github.com/devpool-directory/devpool-directory/blob/development/README.md) · [Contributor terms](https://ubiquitydao.notion.site/Join-the-DevPool-today-09442957f2cf4eb3a37d6d0b98143b7a)

The Opire board supplies up to 20 canonical GitHub issue links per scan. Each original issue is fetched again for its current state and terms; board amounts and availability are never copied as confirmed evidence. The canonical GitHub issue ID is shared across sources to update one record and prevent missed or duplicate alerts. Verification stops on GitHub rate limits. Closed upstream issues remain closed even if still advertised by the board. Unreadable/changed pages and failed issue verification produce scan warnings. Opire payments are arranged by bounty creators after acceptance, so a listing is not proof of escrow or payment.

IssueHunt supplies up to 20 funded issue candidates per scan. The board's USD amount is a funding pool, not an individual payout: IssueHunt terms allow the maintainer to determine the contributor share. Listings without a confirmed individual payout are filtered out rather than added to the opportunity list. Each issue is refreshed from GitHub first; closed and non-positive listings are skipped. Configure `sources.issuehunt.enabled` and `limit` to adjust discovery.

Superteam Earn supplies up to 20 currently open bounties across all skill categories from its public listings API. The site defines bounties as competitive submissions, so its reward amount and rank prizes are treated as a contest pool, not guaranteed individual pay. Competitive pools and entries missing a current deadline, confirmed individual payout or evidence of no upfront cost are filtered out before they enter the opportunity list. Configure `sources.superteam_earn.enabled` and `limit` to adjust discovery.

## Actionable-only opportunity list

Scans keep only `action_now` opportunities that pass every configured qualification check. Unstarted rows that become ineligible are removed from SQLite, including the old `review_needed`, hidden-application and closed rows; records with a non-new work status or logged time are retained. The scan summary reports how many items were fetched, kept, filtered and removed. No priority score affects this filter.

Scan output reports discoveries by source before canonical issue records are merged. All bounty sources pass the same positive-pay, open-state and no-upfront-cost checks, with no default technology restriction. Configure `sources.github_bounty.queries`, `max_pages`, `per_page`, and the `sources.opire_board`, `sources.issuehunt`, and `sources.superteam_earn` `enabled` and `limit` settings to adjust discovery. Remote hiring feeds remain separately configurable.

`config.yaml` also enables Jobicy for all publicly listed skill areas, locations and employment types and the public Lever job feeds for Welo Global, Lionbridge, and RWS. Lever scans the full public board for remote roles across locations so older region-specific listings are not hidden by the per-provider limit. `scan` records matching listings in the JSON evidence report; alerts still require confirmed positive pay, explicit no-upfront-cost evidence, no interview and verified immediate task access. The **Hourly job leads for manual review** list is broader, has no fixed minimum pay target, and does not filter by tech stack or location, so check eligibility, task availability, fees, screening steps, and permission to use AI before applying. Remove `jobicy` or `lever` from `sources.remote_job.providers` to disable that feed. [Jobicy public API](https://jobicy.com/jobs-rss-feed), [Lever Postings API](https://github.com/lever/postings-api)

## Token bounties

Token bounties, including USDT and USDC, use a small, fixed allowlist: BTC, ETH, BNB, XRP, SOL, TRX, DOGE, ADA, LINK and LTC, plus USDT, USDC, DAI, PYUSD, USDS and FDUSD. Every token payout requires a fresh USD quote and verified liquidity before it can qualify. This is a popular-asset selection, not a continuously changing market-cap ranking. Unknown tickers and contract-specific variants stay in `review_needed`.

The published token quantity must have a positive USD value using a CoinGecko quote at most 15 minutes old. The liquidity screen uses 24-hour volume of at least $100,000 and 1,000 times the bounty value; volume is a proxy, not a guaranteed execution price. API failures, stale quotes, testnet tokens, required gas/deposits/staking or unclear terms stay in review. USDC and USDT amounts, including dollar-prefixed listings, use the same market verification as other allowlisted assets. Hourly token amounts remain for review. Alerts show the original quantity, estimated USD value and quote time.

## Scheduled scans and notification history

When no new qualifying task is waiting for notification, the scan sends one short, silent Telegram status (`disable_notification: true`), such as “earn-radar: Chưa tìm thấy task mới.” The message remains visible in chat without an alert sound. Scan errors are called out briefly. Status messages are excluded from opportunity alert counts and do not mark tasks as notified. Telegram must be enabled with credentials and at least one source enabled.

The main-branch workflow serializes scans and restores SQLite history from GitHub Actions cache before scanning. Each run saves a new cache snapshot, including successful notification timestamps, so later runs update existing opportunities and skip delivered alerts. Re-running the same workflow attempt also saves a distinct snapshot. Successful scans separately cache the JSON evidence report for change comparisons and upload a `scan-evidence-<run>-<attempt>` artifact retained for seven days. Failed scans do not republish restored evidence as a fresh report. PR CI runs tests without sending notifications.

The cache is scoped to main and can expire or be evicted by GitHub. A cache miss is explicitly logged and starts new history; cache storage is not a permanent database or an exactly-once delivery guarantee. Local SQLite is separate from the Actions database. Never commit database files or credentials.

## Tests

```bash
pytest -v
```

## Discovery limits and direct task accounts

The scanner covers configured public sources, not every website. GitHub uses bounded pages, Jobicy reads up to 100 current listings then applies the configured result limit, and Superteam uses the returned public listing batch. A private task dashboard cannot be scanned without an authenticated account. No wage, technology or country filter is applied by default; individual eligibility still needs verification before applying.

Evidence reports include screening requirements, current verification time, deadlines, normalized source/category counts, enabled discovery adapters and source errors. `remote_job` denotes the adapter; `by_source` uses its actual provider names (RemoteOK, Jobicy, Lever, etc.). Opire/IssueHunt records share canonical GitHub identities. Rechecking the verification clock alone does not count as a changed listing. Reports remain on disk even when SQLite prunes unstarted non-actionable work.

[Mindrift all-access](https://mindrift.ai/how), [Microworkers](https://www.microworkers.com/faq.php) and [Clickworker](https://www.clickworker.com/clickworker/) are account-based task routes, not public task feeds or verified available assignments. Actual task pay, availability and automation permission must be checked after login; personal registration, identity checks and payment setup require the account owner.
