"""SQLite storage, migrations, and idempotent Opportunity repository."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from earn_radar.hunters.base import Opportunity

VALID_STATUSES: tuple[str, ...] = (
    "new",
    "shortlisted",
    "in_progress",
    "submitted",
    "won",
    "lost",
)

MIGRATIONS: list[tuple[int, str, list[str]]] = [
    (
        1,
        "create_opportunities_table",
        [
            """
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
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_opportunities_kind_score
                ON opportunities (kind, priority_score DESC, created_at DESC)
            """,
        ],
    ),
    (
        2,
        "create_work_logs_table",
        [
            """
            CREATE TABLE IF NOT EXISTS work_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                opportunity_id INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
                hours_spent REAL NOT NULL DEFAULT 0.0,
                earned_usd REAL NOT NULL DEFAULT 0.0,
                notes TEXT NOT NULL DEFAULT '',
                logged_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
        ],
    ),
    (
        3,
        "add_notified_at_column",
        [
            "ALTER TABLE opportunities ADD COLUMN notified_at TEXT",
            """
            CREATE INDEX IF NOT EXISTS idx_opportunities_unnotified
                ON opportunities (notified_at, priority_score DESC)
            """,
        ],
    ),
    (
        4,
        "add_qualification",
        [
            "ALTER TABLE opportunities ADD COLUMN category TEXT NOT NULL DEFAULT 'review_needed'",
            "ALTER TABLE opportunities ADD COLUMN qualification_json TEXT NOT NULL DEFAULT '{}'",
            "ALTER TABLE opportunities ADD COLUMN canonical_url TEXT NOT NULL DEFAULT ''",
            "DROP INDEX IF EXISTS idx_opportunities_kind_score",
            "DROP INDEX IF EXISTS idx_opportunities_unnotified",
            "CREATE INDEX IF NOT EXISTS idx_opportunities_category ON opportunities (category, notified_at, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_opportunities_canonical_url ON opportunities (canonical_url)",
        ],
    ),
]

_BASE_FIELDS = {
    "id", "source", "external_id", "kind", "title", "url", "repo_or_company", "language",
    "reward_usd", "hourly_usd", "competition_count", "created_at", "raw_json", "status", "priority_score",
    "category",
}


def _canonical_url(url: str) -> str:
    match = re.fullmatch(r"https://github\.com/([^/?#]+)/([^/?#]+)/issues/(\d+)/?(?:[?#].*)?", url, re.I)
    if match:
        return f"https://github.com/{match[1].lower()}/{match[2].lower()}/issues/{int(match[3])}"
    return ""


def _row_to_opportunity(row: sqlite3.Row) -> Opportunity:
    """Convert a SQLite row from opportunities into an Opportunity model."""
    qualification = json.loads(row["qualification_json"])
    return Opportunity(
        **{key: value for key, value in qualification.items() if key not in _BASE_FIELDS},
        id=row["id"],
        source=row["source"],
        external_id=row["external_id"],
        kind=row["kind"],
        title=row["title"],
        url=row["url"],
        repo_or_company=row["repo_or_company"],
        language=row["language"],
        reward_usd=row["reward_usd"],
        hourly_usd=row["hourly_usd"],
        competition_count=row["competition_count"],
        created_at=row["created_at"],
        raw_json=row["raw_json"],
        status=row["status"],
        priority_score=row["priority_score"],
        category=row["category"],
    )


class Database:
    """SQLite database wrapper with migration support and idempotent upserts."""

    def __init__(self, db_path: str | Path = "earn_radar.db") -> None:
        self.db_path = str(db_path)

    def connect(self) -> sqlite3.Connection:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        """Context manager that commits/rolls back AND closes the connection."""
        with closing(self.connect()) as conn:
            with conn:
                yield conn

    def migrate(self) -> None:
        with self.session() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            applied = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for version, name, statements in MIGRATIONS:
                if version in applied:
                    continue
                for stmt in statements:
                    conn.execute(stmt)
                if version == 4:
                    for row in conn.execute('SELECT id, url FROM opportunities').fetchall():
                        conn.execute('UPDATE opportunities SET canonical_url = ? WHERE id = ?',
                                     (_canonical_url(row['url']), row['id']))
                conn.execute(
                    "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
                    (version, name),
                )

    def upsert_opportunities(self, items: Iterable[Opportunity]) -> tuple[int, int]:
        """Insert or update opportunities idempotently.

        Returns (inserted_count, updated_count).
        """
        inserted = 0
        updated = 0
        with self.session() as conn:
            for item in items:
                canonical_url = _canonical_url(item.url)
                qualification_json = json.dumps(
                    item.model_dump(mode="json", exclude=_BASE_FIELDS), ensure_ascii=False,
                )
                existing = conn.execute(
                    "SELECT id FROM opportunities WHERE source = ? AND external_id = ?",
                    (item.source, item.external_id),
                ).fetchone()

                conn.execute(
                    """
                    INSERT INTO opportunities (
                        source, external_id, kind, title, url, repo_or_company,
                        language, reward_usd, hourly_usd, competition_count,
                        created_at, raw_json, status, priority_score,
                        category, qualification_json, canonical_url
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source, external_id) DO UPDATE SET
                        title = excluded.title,
                        url = excluded.url,
                        repo_or_company = excluded.repo_or_company,
                        language = excluded.language,
                        reward_usd = excluded.reward_usd,
                        hourly_usd = excluded.hourly_usd,
                        competition_count = excluded.competition_count,
                        raw_json = excluded.raw_json,
                        priority_score = excluded.priority_score,
                        category = excluded.category,
                        qualification_json = excluded.qualification_json,
                        canonical_url = excluded.canonical_url,
                        fetched_at = datetime('now')
                    """,
                    (
                        item.source,
                        item.external_id,
                        item.kind,
                        item.title,
                        item.url,
                        item.repo_or_company,
                        item.language,
                        item.reward_usd,
                        item.hourly_usd,
                        item.competition_count,
                        item.created_at,
                        item.raw_json,
                        item.status,
                        item.priority_score,
                        item.category,
                        qualification_json,
                        canonical_url,
                    ),
                )
                if canonical_url:
                    rows = conn.execute("SELECT * FROM opportunities WHERE canonical_url = ? ORDER BY id", (canonical_url,)).fetchall()
                    def original(row):
                        try:
                            payload = json.loads(row['raw_json'])
                        except (ValueError, TypeError):
                            return False
                        return isinstance(payload, dict) and _canonical_url(str(payload.get('html_url', ''))) == canonical_url
                    primary = next((row for row in rows if original(row)), rows[0])
                    notified = next((row['notified_at'] for row in rows if row['notified_at']), None)
                    for row in rows:
                        q = json.loads(row['qualification_json'])
                        q['duplicate_of'] = None if row['id'] == primary['id'] else canonical_url
                        # Restore original's incoming category; keep all mirrors out of action_now.
                        category = item.category if row['id'] == primary['id'] and row['source'] == item.source and row['external_id'] == item.external_id else row['category']
                        if row['id'] != primary['id']:
                            category = 'review_needed'
                        conn.execute("UPDATE opportunities SET qualification_json=?, category=?, notified_at=COALESCE(notified_at, ?) WHERE id=?", (json.dumps(q), category, notified, row['id']))
                if existing is None:
                    inserted += 1
                else:
                    updated += 1
        return inserted, updated

    def list_opportunities(
        self,
        kind: str | None = None,
        status: str | None = None,
        limit: int = 20,
        category: str | None = "action_now",
        show_hidden: bool = False,
    ) -> list[Opportunity]:
        query = "SELECT * FROM opportunities WHERE 1=1"
        params: list[object] = []
        if category not in (None, "all", "action_now", "hidden_application", "review_needed", "closed_or_expired"):
            raise ValueError(f"Invalid category '{category}'")
        if show_hidden and category == "action_now":
            query += " AND category IN ('action_now', 'hidden_application')"
        elif category not in (None, "all"):
            query += " AND category = ?"
            params.append(category)
        if kind:
            query += " AND kind = ?"
            params.append(kind)
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY julianday(created_at) DESC, COALESCE(reward_usd, hourly_usd, 0) DESC, id ASC LIMIT ?"
        params.append(limit)

        with self.session() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_opportunity(row) for row in rows]

    def get_unnotified_opportunities(self) -> list[Opportunity]:
        """Return actionable, nonduplicate opportunities not yet notified."""
        with self.session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM opportunities
                WHERE notified_at IS NULL AND category = 'action_now'
                    AND json_extract(qualification_json, '$.duplicate_of') IS NULL
                ORDER BY julianday(created_at) DESC, COALESCE(reward_usd, hourly_usd, 0) DESC, id ASC
                """,
            ).fetchall()
        return [_row_to_opportunity(row) for row in rows]

    def requalify(self, filters) -> None:
        from earn_radar.qualification import qualify
        with self.session() as conn:
            rows = conn.execute("SELECT * FROM opportunities").fetchall()
            for row in rows:
                opp = qualify(_row_to_opportunity(row), filters)
                payload = json.dumps(opp.model_dump(mode="json", exclude=_BASE_FIELDS), ensure_ascii=False)
                conn.execute("UPDATE opportunities SET category = ?, qualification_json = ? WHERE id = ?", (opp.category, payload, opp.id))

    def mark_notified(self, opp_ids: list[int]) -> int:
        """Stamp notified_at on unnotified opportunities matching opp_ids.

        Returns the number of rows marked.
        """
        unique_ids = list(dict.fromkeys(opp_ids))
        if not unique_ids:
            return 0
        marked = 0
        chunk_size = 500
        with self.session() as conn:
            for idx in range(0, len(unique_ids), chunk_size):
                chunk = unique_ids[idx : idx + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                cursor = conn.execute(
                    f"""
                    UPDATE opportunities
                    SET notified_at = datetime('now')
                    WHERE notified_at IS NULL AND id IN ({placeholders})
                    """,
                    chunk,
                )
                marked += cursor.rowcount
        return marked

    def get_opportunity(self, opp_id: int) -> Opportunity | None:
        with self.session() as conn:
            row = conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
        if row is None:
            return None
        return _row_to_opportunity(row)

    def log_time(self, opp_id: int, hours: float, notes: str = "") -> None:
        with self.session() as conn:
            conn.execute(
                "INSERT INTO work_logs (opportunity_id, hours_spent, notes) VALUES (?, ?, ?)",
                (opp_id, hours, notes),
            )
            conn.execute(
                "UPDATE opportunities SET status = 'in_progress' WHERE id = ? AND status IN ('new', 'shortlisted')",
                (opp_id,),
            )

    def mark_paid(self, opp_id: int, usd: float) -> None:
        with self.session() as conn:
            conn.execute(
                "INSERT INTO work_logs (opportunity_id, earned_usd, notes) VALUES (?, ?, 'paid')",
                (opp_id, usd),
            )
            conn.execute("UPDATE opportunities SET status = 'won' WHERE id = ?", (opp_id,))

    def update_status(self, opp_id: int, status: str) -> bool:
        """Update an opportunity's lifecycle status.

        Raises ValueError if status is not in VALID_STATUSES.
        Returns True if a matching opportunity row existed.
        """
        if status not in VALID_STATUSES:
            allowed = ", ".join(VALID_STATUSES)
            raise ValueError(f"Invalid status '{status}'. Must be one of: {allowed}")
        with self.session() as conn:
            cursor = conn.execute(
                "UPDATE opportunities SET status = ? WHERE id = ?",
                (status, opp_id),
            )
            return cursor.rowcount > 0

    def get_stats(self) -> list[dict[str, object]]:
        with self.session() as conn:
            rows = conn.execute(
                """
                SELECT
                    o.source AS source,
                    COUNT(DISTINCT o.id) AS total_opps,
                    COUNT(DISTINCT CASE WHEN o.status = 'won' THEN o.id END) AS won_count,
                    COALESCE(SUM(w.hours_spent), 0.0) AS total_hours,
                    COALESCE(SUM(w.earned_usd), 0.0) AS total_earned
                FROM opportunities o
                LEFT JOIN work_logs w ON w.opportunity_id = o.id
                GROUP BY o.source
                ORDER BY total_earned DESC, total_opps DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]
