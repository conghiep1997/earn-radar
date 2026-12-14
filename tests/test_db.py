"""Unit tests for SQLite migrations, filtering, and idempotent upserts."""

import sqlite3
from pathlib import Path

import pytest

from earn_radar.db import MIGRATIONS, VALID_STATUSES, Database
from earn_radar.hunters.base import Opportunity


def _make_opp(ext_id: str = "123", title: str = "Fix bug", kind: str = "bounty") -> Opportunity:
    return Opportunity(
        source="github_bounty" if kind == "bounty" else "remoteok",
        external_id=ext_id,
        kind=kind,  # type: ignore[arg-type]
        title=title,
        url=f"https://example.com/{ext_id}",
        repo_or_company="org/repo",
        reward_usd=100.0 if kind == "bounty" else None,
        hourly_usd=25.0 if kind == "job" else None,
        competition_count=2,
        created_at="2026-12-14T00:00:00Z",
    )


def test_migrate_and_idempotent_upsert(tmp_path: Path) -> None:
    db = Database(tmp_path / "nested" / "test.db")
    db.migrate()
    db.migrate()  # idempotent

    inserted, updated = db.upsert_opportunities([_make_opp("1", "Initial title")])
    assert (inserted, updated) == (1, 0)

    with db.session() as conn:
        conn.execute("UPDATE opportunities SET status = 'shortlisted' WHERE external_id = '1'")

    inserted2, updated2 = db.upsert_opportunities([_make_opp("1", "Updated title")])
    assert (inserted2, updated2) == (0, 1)

    rows = db.list_opportunities(limit=10)
    assert len(rows) == 1
    assert rows[0].title == "Updated title"
    assert rows[0].status == "shortlisted"


def test_list_filters_by_kind_and_status(tmp_path: Path) -> None:
    db = Database(tmp_path / "filter.db")
    db.migrate()
    db.upsert_opportunities([
        _make_opp("b1", "Bounty 1", kind="bounty"),
        _make_opp("j1", "Job 1", kind="job"),
    ])
    assert len(db.list_opportunities(kind="bounty")) == 1
    assert len(db.list_opportunities(kind="job")) == 1
    assert len(db.list_opportunities(status="won")) == 0


def test_update_status_valid_missing_and_invalid(tmp_path: Path) -> None:
    db = Database(tmp_path / "status.db")
    db.migrate()
    db.upsert_opportunities([_make_opp("s1", "Status test")])
    opp = db.list_opportunities()[0]
    assert opp.id is not None
    assert opp.status == "new"

    for status in VALID_STATUSES:
        assert db.update_status(opp.id, status) is True
        refreshed = db.get_opportunity(opp.id)
        assert refreshed is not None
        assert refreshed.status == status

    assert db.update_status(99999, "shortlisted") is False

    with pytest.raises(ValueError, match="Invalid status"):
        db.update_status(opp.id, "archived")


def test_migration_v3_upgrades_v2_database(tmp_path: Path) -> None:
    db_file = tmp_path / "v2.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    for version, name, stmts in MIGRATIONS:
        if version <= 2:
            for stmt in stmts:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
                (version, name),
            )
    conn.execute(
        """
        INSERT INTO opportunities (source, external_id, kind, title, url, created_at, priority_score)
        VALUES ('github_bounty', 'legacy-1', 'bounty', 'Legacy bounty', 'https://example.com/1', '2026-12-14T00:00:00Z', 90.0)
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_file)
    db.migrate()

    with db.session() as check_conn:
        cols = {row["name"] for row in check_conn.execute("PRAGMA table_info(opportunities)").fetchall()}
        versions = {row["version"] for row in check_conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert "notified_at" in cols
    assert 3 in versions

    unnotified = db.get_unnotified_opportunities(80.0)
    assert [o.external_id for o in unnotified] == ["legacy-1"]


def test_get_unnotified_opportunities_and_mark_notified(tmp_path: Path) -> None:
    db = Database(tmp_path / "notify.db")
    db.migrate()

    o_high = _make_opp("high", "High score")
    o_high.priority_score = 92.0
    o_exact = _make_opp("exact", "Exact threshold")
    o_exact.priority_score = 80.0
    o_low = _make_opp("low", "Low score")
    o_low.priority_score = 79.9

    db.upsert_opportunities([o_low, o_exact, o_high])

    unnotified = db.get_unnotified_opportunities(80.0)
    assert [o.external_id for o in unnotified] == ["high", "exact"]
    assert all(o.id is not None for o in unnotified)

    assert db.mark_notified([]) == 0

    high_id = unnotified[0].id
    exact_id = unnotified[1].id
    assert high_id is not None and exact_id is not None

    assert db.mark_notified([high_id]) == 1
    assert [o.external_id for o in db.get_unnotified_opportunities(80.0)] == ["exact"]

    # Re-upserting an already-notified opportunity must preserve notified_at.
    o_high_updated = _make_opp("high", "High score edited")
    o_high_updated.priority_score = 95.0
    db.upsert_opportunities([o_high_updated])
    assert [o.external_id for o in db.get_unnotified_opportunities(80.0)] == ["exact"]

    # Marking an already-notified ID alongside a new one only updates the unnotified row.
    assert db.mark_notified([high_id, exact_id]) == 1
    assert db.get_unnotified_opportunities(80.0) == []
