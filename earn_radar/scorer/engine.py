"""Smart Scorer & Filter for opportunities (0-100 priority_score)."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity


def _parse_created_at(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class OpportunityScorer:
    """Filters and scores opportunities on a 0-100 scale."""

    def __init__(self, filters: FiltersConfig) -> None:
        self.filters = filters
        self.stacks = [s.lower() for s in filters.target_stacks if s.strip()]

    def matched_stacks(self, opp: Opportunity) -> list[str]:
        haystack = f"{opp.title} {opp.language} {opp.repo_or_company}".lower()
        return [s for s in self.stacks if s in haystack]

    def passes_rate_filter(self, opp: Opportunity) -> bool:
        if opp.kind == "bounty" and opp.reward_usd is not None:
            return opp.reward_usd >= self.filters.min_bounty_usd
        if opp.kind == "job" and opp.hourly_usd is not None:
            return opp.hourly_usd >= self.filters.min_hourly_usd
        return True

    def score(self, opp: Opportunity, *, now: datetime | None = None) -> float:
        if not self.passes_rate_filter(opp):
            return 0.0

        # 1. Stack match (0-40 pts)
        matches = self.matched_stacks(opp)
        stack_score = min(40.0, len(matches) * 15.0) if matches else 0.0

        # 2. Freshness (0-25 pts)
        ref_now = now or datetime.now(timezone.utc)
        created = _parse_created_at(opp.created_at)
        if created is not None:
            age_hours = max(0.0, (ref_now - created).total_seconds() / 3600.0)
            if age_hours <= 24.0:
                freshness_score = 25.0
            elif age_hours <= 72.0:
                freshness_score = 15.0
            else:
                freshness_score = 5.0
        else:
            freshness_score = 5.0

        # 3. Low competition (0-20 pts)
        if opp.competition_count == 0:
            comp_score = 20.0
        elif opp.competition_count <= 3:
            comp_score = 12.0
        else:
            comp_score = 4.0

        # 4. Reward / hourly rate attractiveness (0-15 pts)
        rate_score = 0.0
        if opp.kind == "bounty" and opp.reward_usd is not None:
            rate_score = min(15.0, (opp.reward_usd / max(1.0, self.filters.min_bounty_usd)) * 5.0)
        elif opp.kind == "job" and opp.hourly_usd is not None:
            rate_score = min(15.0, (opp.hourly_usd / max(1.0, self.filters.min_hourly_usd)) * 3.0)

        total = stack_score + freshness_score + comp_score + rate_score
        return round(min(100.0, max(0.0, total)), 2)
