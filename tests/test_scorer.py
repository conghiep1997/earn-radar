"""Unit tests for OpportunityScorer."""

from datetime import datetime, timedelta, timezone

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.scorer.engine import OpportunityScorer


def test_scorer_high_priority_fresh_python_bounty() -> None:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    recent = (now - timedelta(hours=2)).isoformat()
    scorer = OpportunityScorer(FiltersConfig(target_stacks=["python", "fastapi"], min_bounty_usd=50.0))

    opp = Opportunity(
        source="github_bounty",
        external_id="1",
        kind="bounty",
        title="Fix FastAPI Python async bug",
        url="https://github.com/org/repo/issues/1",
        reward_usd=150.0,
        competition_count=0,
        created_at=recent,
    )
    score = scorer.score(opp, now=now)
    assert score >= 80.0
    assert score <= 100.0


def test_scorer_rejects_below_min_rate() -> None:
    scorer = OpportunityScorer(FiltersConfig(min_hourly_usd=5.0, min_bounty_usd=50.0))
    low_bounty = Opportunity(
        source="github_bounty",
        external_id="2",
        kind="bounty",
        title="Python fix",
        url="https://github.com/org/repo/issues/2",
        reward_usd=20.0,
        created_at="2026-12-14T10:00:00Z",
    )
    low_job = Opportunity(
        source="remoteok",
        external_id="3",
        kind="job",
        title="Python dev",
        url="https://remoteok.com/3",
        hourly_usd=3.0,
        created_at="2026-12-14T10:00:00Z",
    )
    assert scorer.score(low_bounty) == 0.0
    assert scorer.score(low_job) == 0.0
