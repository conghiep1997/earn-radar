> Historical implementation outline. Current qualification behavior and acceptance criteria are defined in JOB_QUALIFICATION_PLAN.md and README.md; the scoring design below is superseded.

# `earn-radar` — Implementation Plan

## 1. Architecture & Directory Structure

```text
earn-radar/
├── IMPLEMENTATION_PLAN.md
├── pyproject.toml
├── config.yaml
├── .env.example
├── earn_radar/
│   ├── __init__.py
│   ├── config.py                  # YAML + env config loader (Pydantic)
│   ├── db.py                      # SQLite connection, migrations, idempotent Opportunity repo
│   ├── cli.py                     # Typer CLI entrypoint (`earn-radar`)
│   ├── hunters/
│   │   ├── __init__.py
│   │   ├── base.py                # BaseHunter ABC & Opportunity normalized schema
│   │   ├── github_bounty_hunter.py # GitHub Issues (bounty/paid/reward, Algora/Opire/IssueHunt)
│   │   └── remote_job_hunter.py   # RemoteOK, Remotive, We Work Remotely, HN Hiring
│   ├── scorer/                    # [Phase 2] Stack/rate filter & priority_score (0-100)
│   │   ├── __init__.py
│   │   └── engine.py
│   ├── notifier/                  # [Phase 2] Telegram Bot & Discord Webhook alerts (>=80)
│   │   ├── __init__.py
│   │   └── dispatcher.py
│   ├── executor/                  # [Phase 3] prep-bounty (ACTION_PLAN.md) & draft-proposal
│   │   ├── __init__.py
│   │   ├── bounty_prep.py
│   │   └── proposal_drafter.py
│   └── tracker/                   # [Phase 3] Status workflow, log-time, mark-paid, stats
│       ├── __init__.py
│       └── analytics.py
└── tests/
    ├── __init__.py
    ├── test_db.py
    ├── test_github_bounty_hunter.py
    ├── test_remote_job_hunter.py
    └── test_cli.py
```

---

## 2. SQLite Schema & Idempotency

### `schema_migrations`
```sql
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
);
```

### `opportunities`
```sql
CREATE TABLE IF NOT EXISTS opportunities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('bounty', 'job')),
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    repo_or_company TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    reward_usd REAL,
    hourly_usd REAL,
    competition_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL DEFAULT (datetime('now')),
    raw_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'shortlisted', 'in_progress', 'submitted', 'won', 'lost')),
    priority_score REAL NOT NULL DEFAULT 0.0,
    UNIQUE (source, external_id)
);
```
- **Idempotency:** `UNIQUE (source, external_id)` with `ON CONFLICT(source, external_id) DO UPDATE SET ...` ensures re-running `earn-radar scan` updates mutable fields (`title`, `reward_usd`, `hourly_usd`, `competition_count`, `raw_json`, `fetched_at`) without creating duplicates or overwriting user `status`.

### `work_logs` (Phase 3)
```sql
CREATE TABLE IF NOT EXISTS work_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
    hours_spent REAL NOT NULL DEFAULT 0.0,
    earned_usd REAL NOT NULL DEFAULT 0.0,
    notes TEXT NOT NULL DEFAULT '',
    logged_at TEXT NOT NULL DEFAULT (datetime('now'))
);
```

---

## 3. Test Case List

### Phase 1 (Implemented Now)
- `tests/test_db.py`:
  - Migration runner initializes `schema_migrations` and `opportunities` idempotently.
  - Upserting the same `(source, external_id)` twice inserts 1 row and preserves `status`.
  - Filtering by `kind` and `limit` works as expected.
- `tests/test_github_bounty_hunter.py`:
  - Parses GitHub Search API response with `$150`, `USD 200`, `500$` reward patterns.
  - Extracts `competition_count` from `comments`, `language`/`repo_or_company` from `repository_url`.
  - Handles optional `GITHUB_TOKEN` header and empty/error responses gracefully.
- `tests/test_remote_job_hunter.py`:
  - Parses RemoteOK JSON API, Remotive JSON API, We Work Remotely RSS XML, and HN Algolia API.
  - Normalizes salary/hourly rates into `hourly_usd` / `reward_usd`.
- `tests/test_cli.py`:
  - `earn-radar scan` runs hunters, stores results idempotently, and prints summary.
  - `earn-radar list --kind bounty --limit 5` outputs formatted table/rows.

### Phase 2 (Planned)
- `test_scorer.py`: Stack matching, min rate (`>= $5/hr`, `>= $50/bounty`), freshness (<24h), low competition bonus, `priority_score` bounds `[0, 100]`.
- `test_notifier.py`: Telegram & Discord webhook dispatch only when `priority_score >= 80` and enabled in `.env`.

### Phase 3 (Planned)
- `test_executor.py`: `prep-bounty` shallow clone + `ACTION_PLAN.md` generation; `draft-proposal` <150 words using `my_profile.yaml`.
- `test_tracker.py`: Status transitions, `log-time`, `mark-paid`, and `stats` effective USD/hour calculation per source.
