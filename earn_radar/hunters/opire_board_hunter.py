"""Discover canonical GitHub issues from Opire's public bounty board."""

from __future__ import annotations

import re

import httpx

from earn_radar.hunters.base import BaseHunter, Opportunity
from earn_radar.hunters.github_bounty_hunter import (
    GitHubPullRequestCandidate, GitHubVerificationError, refresh_github_opportunity, verification_summary,
)

BOARD_URL = 'https://app.opire.dev/home'
_ISSUES = re.compile(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/\d+(?!\d)')


class OpireBoardHunter(BaseHunter):
    """Board inclusion discovers candidates; only canonical issue terms qualify them."""

    source_name = 'opire_board'

    def __init__(self, limit: int = 20, client: httpx.Client | None = None):
        self.limit = max(1, min(limit, 100))
        self._external_client = client
        self.errors: list[str] = []

    def fetch(self) -> list[Opportunity]:
        self.errors.clear()
        client = self._external_client or httpx.Client(timeout=20, follow_redirects=False)
        try:
            try:
                response = client.get(BOARD_URL)
                response.raise_for_status()
            except httpx.HTTPError:
                self.errors.append('Opire board could not be fetched')
                return []
            urls = list(dict.fromkeys(_ISSUES.findall(response.text)))[:self.limit]
            if not urls:
                self.errors.append('Opire board returned no readable GitHub issue links; its format may have changed')
                return []
            results = []
            for url in urls:
                candidate = Opportunity(source='github_bounty', external_id=url.lower(),
                                        kind='bounty', title='Opire bounty candidate', url=url, created_at='')
                try:
                    # Never inherit board money/OPEN claims: this retrieves current
                    # issue state and published terms via GitHub's canonical API.
                    results.append(refresh_github_opportunity(candidate, client))
                except GitHubPullRequestCandidate:
                    continue
                except ValueError as exc:
                    self.errors.append(f'Opire candidate could not be verified ({verification_summary(exc)}): {url}')
                    if isinstance(exc, GitHubVerificationError) and exc.status_code in {403, 429}:
                        self.errors.append('GitHub rate limit reached while verifying Opire candidates')
                        break
            return results
        finally:
            if self._external_client is None:
                client.close()
