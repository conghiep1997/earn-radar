"""Unit tests for SQLite migrations, filtering, and idempotent upserts."""

from pathlib import Path

from earn_radar.db import Database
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
