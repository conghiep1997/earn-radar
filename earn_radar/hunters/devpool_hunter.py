"""Find priced DevPool work and refresh each lead from the original GitHub issue."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

import httpx

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.hunters.github_bounty_hunter import (
    GitHubPullRequestCandidate,
    GitHubVerificationError,
    refresh_github_opportunity,
    verification_summary,
)
from earn_radar.qualification import qualify

FEED_URL = ('https://raw.githubusercontent.com/devpool-directory/devpool-directory/'
            '__STORAGE__/partner-open-issues.json')
_ISSUE_URL = re.compile(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*/?')
_PRICE = re.compile(r'Price:\s*([0-9]{1,12}(?:\.[0-9]{1,8})?)\s+USD', re.I)
_OUT_OF_SCOPE = {
    'No matching target stack',
    'Task description missing',
    'Issue is claimed, reserved, or lacks published task details',
    'Issue does not accept a pull request',
}


@dataclass
class DevPoolLead:
    url: str
    title: str
    price_label: str
    upfront_cost: bool | None
    reasons: list[str]


class DevPoolHunter:
    """DevPool pricing supplies leads for the evidence report."""

    source_name = 'devpool'

    def __init__(self, *, filters: FiltersConfig, limit: int = 20, client: httpx.Client | None = None):
        self.filters = filters
        self.limit = limit
        self._external_client = client
        self.errors: list[str] = []

    def _price_label(self, labels: list) -> str | None:
        prices = [label for label in labels if isinstance(label, str) and label.lower().startswith('price:')]
        if len(prices) != 1:
            return None
        match = _PRICE.fullmatch(prices[0])
        if match and Decimal(match[1]) >= Decimal(str(self.filters.min_bounty_usd)):
            return prices[0]
        return None

    def _candidate_urls(self, client: httpx.Client) -> list[str]:
        response = client.get(FEED_URL, follow_redirects=False)
        response.raise_for_status()
        feed = response.json()
        if not isinstance(feed, list):
            raise ValueError('expected the DevPool listing array')
        candidates = []
        checked_at = datetime.now(timezone.utc).isoformat()
        for row in feed:
            if not isinstance(row, dict) or row.get('state') != 'open' or row.get('assignees') != []:
                continue
            url, labels, updated_at = row.get('url'), row.get('labels'), row.get('updated_at')
            if (isinstance(url, str) and _ISSUE_URL.fullmatch(url)
                    and isinstance(updated_at, str) and isinstance(labels, list) and self._price_label(labels)):
                title = row.get('title')
                body = row.get('body')
                if not isinstance(title, str) or not title.strip() or not isinstance(body, str):
                    continue
                listing = Opportunity(
                    source=self.source_name, external_id=url.lower(), kind='bounty', title=title,
                    url=url, created_at=str(row.get('created_at') or ''), source_state='open',
                    verified_at=checked_at,
                    raw_json=json.dumps({'state': 'open', 'body': body, 'labels': labels}),
                )
                qualification = qualify(listing, self.filters)
                if _OUT_OF_SCOPE.intersection(qualification.classification_reasons):
                    continue
                candidates.append((updated_at, url.rstrip('/')))
        urls: dict[str, str] = {}
        for _, url in sorted(candidates, reverse=True):
            urls.setdefault(url.lower(), url)
        return list(urls.values())[:self.limit]

    def fetch(self) -> list[DevPoolLead]:
        self.errors.clear()
        client = self._external_client or httpx.Client(timeout=15, follow_redirects=False)
        try:
            try:
                urls = self._candidate_urls(client)
            except httpx.HTTPStatusError as exc:
                self.errors.append(f'DevPool feed could not be fetched (HTTP {exc.response.status_code})')
                return []
            except (httpx.RequestError, ValueError) as exc:
                self.errors.append(f'DevPool feed could not be read ({type(exc).__name__})')
                return []

            leads: dict[str, DevPoolLead] = {}
            for url in urls:
                candidate = Opportunity(source=self.source_name, external_id=url.lower(), kind='bounty',
                                        title='DevPool listing', url=url, created_at='')
                try:
                    fresh = refresh_github_opportunity(candidate, client)
                except GitHubPullRequestCandidate:
                    continue
                except GitHubVerificationError as exc:
                    if exc.status_code == 404:
                        continue
                    self.errors.append(f'DevPool issue could not be verified ({verification_summary(exc)}): {url}')
                    if exc.status_code in {403, 429}:
                        break
                    continue
                if fresh.source_state != 'open':
                    continue
                payload = json.loads(fresh.raw_json)
                if payload.get('locked') is True or payload.get('assignees') != []:
                    continue
                labels = [label.get('name') for label in payload.get('labels', []) if isinstance(label, dict)]
                price = self._price_label(labels)
                if price is None:
                    continue
                checked = qualify(fresh, self.filters)
                if (checked.upfront_cost is True or checked.category in {'closed_or_expired', 'hidden_application'}
                        or _OUT_OF_SCOPE.intersection(checked.classification_reasons)):
                    continue
                reasons = ['DevPool reward asset, liquidity and payout eligibility require verification']
                if checked.upfront_cost is None:
                    reasons.append('Upfront cost present or unknown')
                leads[fresh.url.rstrip('/').lower()] = DevPoolLead(
                    fresh.url, fresh.title, price, checked.upfront_cost, reasons,
                )
            return list(leads.values())
        finally:
            if self._external_client is None:
                client.close()
