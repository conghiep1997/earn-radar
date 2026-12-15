"""Base hunter interface and normalized Opportunity schema."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel, Field


class Opportunity(BaseModel):
    """Normalized opportunity record across all bounty and job sources."""

    id: int | None = None
    source: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    kind: Literal["bounty", "job"]
    title: str = Field(min_length=1)
    url: str = Field(min_length=1)
    repo_or_company: str = ""
    language: str = ""
    reward_usd: float | None = Field(default=None, ge=0.0)
    hourly_usd: float | None = Field(default=None, ge=0.0)
    competition_count: int = Field(default=0, ge=0)
    created_at: str
    raw_json: str = "{}"
    status: Literal["new", "shortlisted", "in_progress", "submitted", "won", "lost"] = "new"
    # Kept solely for compatibility with old databases; never a qualification signal.
    priority_score: float = Field(default=0.0, ge=0.0, le=100.0)
    category: Literal["action_now", "hidden_application", "review_needed", "closed_or_expired"] = "review_needed"
    reward_amount: float | None = Field(default=None, ge=0.0)
    funding_pool_usd: float | None = Field(default=None, ge=0.0)
    currency: str = ""
    payout_type: str = "unknown"
    reward_confirmed: bool = False
    requires_application: bool | None = None
    requires_interview: bool | None = None
    upfront_cost: bool | None = None
    deliverable: str = ""
    acceptance_criteria: str = ""
    submission_method: str = ""
    deadline: str | None = None
    source_state: str = "unknown"
    verified_at: str | None = None
    classification_reasons: list[str] = Field(default_factory=list)
    duplicate_of: str | None = None
    token_network: str = ''
    token_contract: str = ''
    token_asset_id: str = ''
    token_price_usd: float | None = None
    token_volume_24h_usd: float | None = None
    token_price_checked_at: str | None = None
    token_price_source: str = ''
    token_liquidity_verified: bool = False


class BaseHunter(ABC):
    """Abstract base class for all opportunity hunters."""

    source_name: str = "base"

    @abstractmethod
    def fetch(self) -> list[Opportunity]:
        """Fetch and normalize opportunities from the source."""
        raise NotImplementedError
