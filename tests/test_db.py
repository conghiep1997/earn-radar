"""Unit tests for SQLite migrations, filtering, and idempotent upserts."""

import sqlite3
from datetime import datetime, timezone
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
        category="action_now",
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

    assert db.get_unnotified_opportunities() == []
    assert db.list_opportunities() == []
    assert db.list_opportunities(category="review_needed")[0].external_id == "legacy-1"


def test_get_unnotified_opportunities_and_mark_notified(tmp_path: Path) -> None:
    db = Database(tmp_path / "notify.db")
    db.migrate()

    o_high = _make_opp("high", "High score")
    o_high.priority_score = 92.0
    o_exact = _make_opp("exact", "Exact threshold")
    o_exact.priority_score = 80.0
    o_low = _make_opp("low", "Review despite high score")
    o_low.priority_score = 79.9
    o_low.category = "review_needed"

    db.upsert_opportunities([o_low, o_exact, o_high])

    unnotified = db.get_unnotified_opportunities()
    assert [o.external_id for o in unnotified] == ["exact", "high"]
    assert all(o.id is not None for o in unnotified)

    assert db.mark_notified([]) == 0

    high_id = unnotified[1].id
    exact_id = unnotified[0].id
    assert high_id is not None and exact_id is not None

    assert db.mark_notified([high_id]) == 1
    assert [o.external_id for o in db.get_unnotified_opportunities()] == ["exact"]

    # Re-upserting an already-notified opportunity must preserve notified_at.
    o_high_updated = _make_opp("high", "High score edited")
    o_high_updated.priority_score = 95.0
    db.upsert_opportunities([o_high_updated])
    assert [o.external_id for o in db.get_unnotified_opportunities()] == ["exact"]

    # Marking an already-notified ID alongside a new one only updates the unnotified row.
    assert db.mark_notified([high_id, exact_id]) == 1
    assert db.get_unnotified_opportunities() == []


def test_qualification_migration_preserves_user_state_and_payload(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT, applied_at TEXT)")
        for version, name, statements in MIGRATIONS:
            if version > 3:
                continue
            for statement in statements:
                conn.execute(statement)
            conn.execute("INSERT INTO schema_migrations(version, name) VALUES (?, ?)", (version, name))
        conn.execute(
            "INSERT INTO opportunities(source, external_id, kind, title, url, created_at, status, notified_at, raw_json) "
            "VALUES ('github_bounty', 'legacy', 'bounty', 'Legacy', 'https://example.com', '2026-12-14', 'in_progress', '2026-12-13', '{\"body\":\"original\"}')"
        )
    db = Database(path)
    db.migrate()
    db.migrate()
    row = db.list_opportunities(category="all")[0]
    assert row.category == "review_needed"
    assert row.status == "in_progress"
    assert row.raw_json == '{"body":"original"}'
    with db.session() as conn:
        assert conn.execute("SELECT notified_at FROM opportunities").fetchone()[0] == "2026-12-13"
    assert not db.get_unnotified_opportunities()


def test_sort_dates_then_rewards_ignores_score_and_supports_hidden(tmp_path: Path) -> None:
    db = Database(tmp_path / "sort.db")
    db.migrate()
    older = _make_opp("old")
    older.created_at = "2026-12-13T23:00:00Z"
    older.priority_score = 100
    lower = _make_opp("lower")
    lower.reward_usd = 5
    higher = _make_opp("higher")
    higher.created_at = "2026-12-14T07:00:00+07:00"
    higher.reward_usd = 50
    hidden = _make_opp("hidden", kind="job")
    hidden.category = "hidden_application"
    db.upsert_opportunities([older, lower, higher, hidden])
    assert [o.external_id for o in db.list_opportunities()] == ["higher", "lower", "old"]
    assert "hidden" in [o.external_id for o in db.list_opportunities(show_hidden=True)]
    assert [o.external_id for o in db.list_opportunities(category="hidden_application")] == ["hidden"]
    with pytest.raises(ValueError, match="Invalid category"):
        db.list_opportunities(category="wrong")


def test_prune_non_actionable_removes_only_unstarted_unworked_rows(tmp_path: Path) -> None:
    db = Database(tmp_path / "prune.db")
    db.migrate()
    action = _make_opp("action")
    review = _make_opp("review")
    review.category = "review_needed"
    progress = _make_opp("progress")
    progress.status = "in_progress"
    progress.category = "review_needed"
    logged = _make_opp("logged")
    logged.category = "review_needed"
    db.upsert_opportunities([action, review, progress, logged])
    db.log_time(4, 1.0, "started")

    assert db.prune_non_actionable() == 1
    assert {row.external_id for row in db.list_opportunities(category="all")} == {"action", "progress", "logged"}


def test_prune_archive_preserves_notification_dedupe(tmp_path: Path) -> None:
    db = Database(tmp_path / "prune-notification.db")
    db.migrate()
    actionable = _make_opp("notified")
    db.upsert_opportunities([actionable])
    db.mark_notified([1])

    blocked = actionable.model_copy(update={"category": "review_needed"})
    db.upsert_opportunities([blocked])
    assert db.prune_non_actionable() == 1
    assert db.list_opportunities(category="all") == []

    db.upsert_opportunities([actionable])
    assert db.list_opportunities(category="all")[0].category == "action_now"
    assert db.get_unnotified_opportunities() == []


def test_prune_archive_dedupes_when_source_key_changes(tmp_path: Path) -> None:
    import json

    db = Database(tmp_path / "prune-canonical.db")
    db.migrate()
    url = "https://github.com/org/repo/issues/42"
    legacy = _make_opp(url)
    legacy.source = "opire_board"
    legacy.url = url
    legacy.raw_json = json.dumps({"html_url": url})
    db.upsert_opportunities([legacy])
    db.mark_notified([1])
    legacy.category = "review_needed"
    db.upsert_opportunities([legacy])
    assert db.prune_non_actionable() == 1

    current = _make_opp("42")
    current.url = url
    current.raw_json = json.dumps({"html_url": url, "state": "open"})
    db.upsert_opportunities([current])

    assert db.list_opportunities(category="all")[0].source == "github_bounty"
    assert db.get_unnotified_opportunities() == []


def test_canonical_mirror_cannot_consume_original_issuehunt_archive(tmp_path: Path) -> None:
    import json

    from earn_radar.config import FiltersConfig
    from earn_radar.qualification import extract_evidence, qualify

    db = Database(tmp_path / "issuehunt-mirror.db")
    db.migrate()
    url = "https://github.com/acme/python-tool/issues/42"
    original = _make_opp("1")
    original.url = url
    original.language = "python"
    original.category = "review_needed"
    original.raw_json = json.dumps({"state": "open", "html_url": url,
        "issuehunt": {"funded": True, "pool_usd": 20, "share_confirmed": False}})
    original.funding_pool_usd = 20
    db.upsert_opportunities([original])
    assert db.prune_non_actionable() == 1

    mirror = _make_opp("888")
    mirror.url = url
    mirror.language = "python"
    mirror.raw_json = json.dumps({"state": "open", "html_url": "https://github.com/acme/python-tool/issues/888",
        "body": "Reward: $20\nDeliverable: Fix bug\nAcceptance: Tests pass\nSubmission: PR\nNo upfront costs."})
    mirror.verified_at = datetime.now(timezone.utc).isoformat()
    mirror = qualify(extract_evidence(mirror), FiltersConfig())
    db.upsert_opportunities([mirror])

    with db.session() as conn:
        assert conn.execute("SELECT 1 FROM opportunity_archive WHERE source = 'github_bounty' AND external_id = '1'").fetchone()

    recovered = _make_opp("1")
    recovered.url = url
    recovered.language = "python"
    recovered.verified_at = datetime.now(timezone.utc).isoformat()
    recovered.raw_json = json.dumps({"state": "open", "html_url": url,
        "body": "Reward: $20\nDeliverable: Fix bug\nAcceptance: Tests pass\nSubmission: PR\nNo upfront costs."})
    recovered = qualify(extract_evidence(recovered), FiltersConfig())
    assert recovered.category == "action_now"
    db.upsert_opportunities([recovered])
    db.prune_non_actionable()

    active = db.list_opportunities(category="all")
    assert all(row.category == "review_needed" for row in active)
    assert not db.get_unnotified_opportunities()


def test_qualification_roundtrip_and_canonical_duplicates(tmp_path: Path) -> None:
    db = Database(tmp_path / "duplicates.db")
    db.migrate()
    original = _make_opp("original")
    original.url = "https://github.com/Org/Repo/issues/1"
    original.currency = "USDC"
    original.reward_amount = 10
    original.acceptance_criteria = "Tests pass"
    original.classification_reasons = ["Confirmed fixed payout"]
    mirror = original.model_copy(deep=True)
    mirror.external_id = "mirror"
    mirror.source = "mirror_feed"
    mirror.url = "https://github.com/org/repo/issues/1/?ref=mirror#body"
    db.upsert_opportunities([original, mirror])
    rows = db.list_opportunities(category="all")
    assert len(rows) == 2
    primary = next(o for o in rows if o.external_id == "original")
    duplicate = next(o for o in rows if o.external_id == "mirror")
    assert primary.currency == "USDC"
    assert primary.reward_amount == 10
    assert primary.acceptance_criteria == "Tests pass"
    assert duplicate.category == "review_needed"
    assert duplicate.duplicate_of == "https://github.com/org/repo/issues/1"
    assert [o.external_id for o in db.get_unnotified_opportunities()] == ["original"]
    db.upsert_opportunities([mirror, original])
    assert [o.external_id for o in db.get_unnotified_opportunities()] == ["original"]


def test_issuehunt_review_metadata_survives_later_github_only_scan(tmp_path: Path) -> None:
    import json

    from earn_radar.config import FiltersConfig
    from earn_radar.qualification import extract_evidence, qualify

    db = Database(tmp_path / "issuehunt-persistence.db")
    db.migrate()
    first = _make_opp("501")
    first.url = "https://github.com/acme/python-tool/issues/1"
    first.reward_usd = None
    first.raw_json = json.dumps({"issuehunt": {"funded": True, "pool_usd": 20, "share_confirmed": False}})
    first.funding_pool_usd = 20
    first.category = "review_needed"
    db.upsert_opportunities([first])
    assert db.prune_non_actionable() == 1
    assert db.list_opportunities(category="all") == []

    later = first.model_copy(deep=True)
    later.raw_json = json.dumps({
        "id": 501, "html_url": later.url, "state": "open", "title": "Fix bug",
        "body": "Task: Fix Python bug\nReward: $25\nDeliverable: Fix Python bug\nAcceptance: Tests pass\nSubmission: Pull request\nNo upfront costs.",
    })
    later.language = "python"
    later.verified_at = datetime.now(timezone.utc).isoformat()
    later.funding_pool_usd = None
    later.reward_usd = 25
    later.reward_amount = 25
    later.reward_confirmed = True
    later.currency = "USD"
    later.deliverable = "Fix bug"
    later.acceptance_criteria = "Tests pass"
    later.submission_method = "Pull request"
    later.upfront_cost = False
    later = qualify(extract_evidence(later), FiltersConfig())
    assert later.category == "action_now"
    db.upsert_opportunities([later])

    stored = db.list_opportunities(category="all")[0]
    assert stored.funding_pool_usd == 20
    assert json.loads(stored.raw_json)["issuehunt"]["share_confirmed"] is False
    classified = qualify(extract_evidence(stored), FiltersConfig())
    assert classified.category == "review_needed"
    assert db.prune_non_actionable() == 1
    assert db.list_opportunities(category="all") == []
    assert not db.get_unnotified_opportunities()
