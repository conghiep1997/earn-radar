"""Find priced DevPool work and refresh each lead from the original GitHub issue."""

from __future__ import annotations

import json
import os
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
_ISSUE_URL = re.compile(
    r'https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/([1-9][0-9]*)/?'
)
_PRICE = re.compile(r'Price:\s*([0-9]{1,12}(?:\.[0-9]{1,8})?)\s+USD', re.I)
_CLAIM_COMMAND = re.compile(r'(?im)^\s*/(start|stop)(?:\s|$)')
_RESTRICTED = re.compile(
    r'\byou must be (?:a )?core team member\b'
    r'|\bexternal contributors? (?:are )?not eligible\b'
    r'|\bcore team only\b'
    r'|\bonly (?:the )?core team (?:may|can|is eligible)\b'
    r'|\bonly core team members? (?:are )?eligible\b'
    r'|\brewards? (?:are )?(?:reserved|restricted) to the core team\b', re.I,
)
_COMPLETED = re.compile(
    r'\bparked\b.{0,250}\balready satisfied\b'
    r'|\balready satisfied\b.{0,250}\bon its base\b'
    r'|\bimplemented in (?:a )?(?:pr|pull request)\b'
    r'|\b(?:mvp|minimum viable product) is ready\b'
    r'|\b(?:pr|pull request) submitted\b', re.I | re.S,
)
_DISQUALIFIED = re.compile(
    r'@([A-Za-z0-9-]+).{0,80}\byou have shown no activity\b.{0,80}'
    r'\bhave been disqualified from this task\b', re.I | re.S,
)
_DISQUALIFICATION_BOTS = {'ubiquibot[bot]', 'ubiquity-os[bot]', 'ubiquity-os-beta[bot]'}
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
        self._rate_limited = False

    def _price_label(self, labels: list) -> str | None:
        prices = [label for label in labels if isinstance(label, str) and label.lower().startswith('price:')]
        if len(prices) != 1:
            return None
        match = _PRICE.fullmatch(prices[0])
        if match and Decimal(match[1]) > 0 and Decimal(match[1]) >= Decimal(str(self.filters.min_bounty_usd)):
            return prices[0]
        return None

    def _comments_allow_listing(
        self, client: httpx.Client, url: str, issue_body: str = '', expected_comments: int | None = None,
    ) -> bool | None:
        """Return None when GitHub evidence is incomplete; fail closed in that case."""
        if _RESTRICTED.search(issue_body) or _COMPLETED.search(issue_body):
            return False
        match = _ISSUE_URL.fullmatch(url)
        if match is None:
            return None
        owner, repo, number = match.groups()
        headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'earn-radar/0.1.0'}
        if token := os.getenv('GITHUB_TOKEN', '').strip():
            headers['Authorization'] = f'Bearer {token}'

        comments: list[dict] = []
        page = 1
        while page <= 10:
            try:
                response = client.get(
                    f'https://api.github.com/repos/{owner}/{repo}/issues/{number}/comments',
                    headers=headers,
                    params={'per_page': 100, 'page': page},
                    follow_redirects=False,
                )
                response.raise_for_status()
                batch = response.json()
            except httpx.HTTPStatusError as exc:
                self.errors.append(f'DevPool issue eligibility could not be verified (HTTP {exc.response.status_code}): {url}')
                self._rate_limited = exc.response.status_code in {403, 429}
                return None
            except (httpx.RequestError, ValueError):
                self.errors.append(f'DevPool issue eligibility could not be verified (comments unavailable): {url}')
                return None
            if not isinstance(batch, list) or any(
                not isinstance(row, dict) or not isinstance(row.get('body'), str)
                or not isinstance(row.get('created_at'), str) for row in batch
            ):
                self.errors.append(f'DevPool issue eligibility could not be verified (malformed comments): {url}')
                return None
            comments.extend(batch)
            has_next = 'next' in response.links
            needs_next_page = has_next or (expected_comments is None and len(batch) == 100)
            if expected_comments is not None and len(comments) < expected_comments:
                needs_next_page = True
            if needs_next_page:
                if not batch:
                    self.errors.append(f'DevPool issue eligibility could not be verified (incomplete comment history): {url}')
                    return None
                page += 1
                continue
            break
        else:
            self.errors.append(f'DevPool issue eligibility could not be verified (comment history exceeds 1000): {url}')
            return None
        if expected_comments is not None and len(comments) < expected_comments:
            self.errors.append(f'DevPool issue eligibility could not be verified (incomplete comment history): {url}')
            return None

        events = []
        for index, comment in enumerate(comments):
            try:
                created_at = datetime.fromisoformat(comment['created_at'].replace('Z', '+00:00'))
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=timezone.utc)
            except ValueError:
                self.errors.append(f'DevPool issue eligibility could not be verified (invalid comment timestamp): {url}')
                return None
            body = comment['body']
            if _RESTRICTED.search(body) or _COMPLETED.search(body):
                return False
            user = comment.get('user')
            login = user.get('login') if isinstance(user, dict) else None
            for command in _CLAIM_COMMAND.finditer(body):
                action = command.group(1).casefold()
                if not isinstance(login, str):
                    if action == 'start':
                        # Without the author we cannot safely pair a later release command.
                        events.append((created_at, index, None, 'start'))
                    continue
                events.append((created_at, index, login.casefold(), action))
            for disqualification in _DISQUALIFIED.finditer(body):
                if isinstance(login, str) and login.casefold() in _DISQUALIFICATION_BOTS:
                    events.append((created_at, index, disqualification.group(1).casefold(), 'disqualified'))

        active_claimants: set[str | None] = set()
        events.sort(key=lambda item: (item[0], item[1]))
        for _, _, claimant, action in events:
            if action == 'start':
                active_claimants.add(claimant)
            elif action in {'stop', 'disqualified'} and claimant is not None:
                active_claimants.discard(claimant)
        return not active_claimants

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
        self._rate_limited = False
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
                issue_body = payload.get('body') if isinstance(payload.get('body'), str) else ''
                comment_count = payload.get('comments')
                if type(comment_count) is not int or comment_count < 0:
                    comment_count = None
                if self._comments_allow_listing(client, fresh.url, issue_body, comment_count) is not True:
                    if self._rate_limited:
                        break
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
