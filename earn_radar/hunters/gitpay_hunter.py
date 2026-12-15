"""Read public Gitpay bounty evidence using the Explore endpoints."""

from datetime import datetime, timezone
from decimal import Decimal, DecimalException, ROUND_DOWN
import json
import re

import httpx

from earn_radar.hunters.base import BaseHunter, Opportunity

BASE_URL = 'https://gitpay.me'
ISSUE_URL = re.compile(r'https://github\.com/[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+/issues/[1-9]\d*/?')


def stored_listing(opp: Opportunity) -> dict | None:
    try:
        listing = json.loads(opp.raw_json).get('gitpay')
    except (AttributeError, TypeError, ValueError):
        return None
    return listing if isinstance(listing, dict) else None


def contributor_payout(task: dict) -> Decimal | None:
    if (
        task.get('private') is not False or task.get('not_listed') is not False
        or task.get('status') != 'open' or task.get('state') != 'funded'
        or task.get('paid') is not False or 'assigned' not in task or task['assigned'] is not None
        or task.get('closed_reason') or task.get('claimed_at') or task.get('completed_at')
    ):
        return None
    try:
        funded_at = datetime.fromisoformat(task['funded_at'])
        if funded_at.tzinfo is None or funded_at > datetime.now(timezone.utc):
            return None
        value = Decimal(str(task['value']))
        if not value.is_finite() or value <= 0:
            return None
        orders = task.get('orders')
        if not isinstance(orders, list) or not all(isinstance(order, dict) for order in orders):
            return None
        settled = {}
        for order in orders:
            if order.get('status') != 'succeeded' or order.get('paid') is not True:
                continue
            order_id = order.get('id')
            amount = Decimal(str(order.get('amount')))
            if (type(order_id) is not int or order_id in settled or order.get('currency') != 'usd'
                    or not amount.is_finite() or amount <= 0):
                return None
            settled[order_id] = amount
        if sum(settled.values()) != value:
            return None
        # Gitpay documents that contributors receive 92% of paid bounty value.
        return (value * Decimal('0.92')).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
    except (DecimalException, KeyError, TypeError, ValueError):
        return None


def read_listing(client: httpx.Client, listing_id: int, issue_url: str, *, payout_ready: bool) -> dict:
    if type(listing_id) is not int or listing_id < 1:
        raise ValueError('Invalid Gitpay listing ID')
    response = client.get(f'{BASE_URL}/tasks/fetch/{listing_id}')
    response.raise_for_status()
    task = response.json()
    if (not isinstance(task, dict) or type(task.get('id')) is not int
            or task['id'] != listing_id or task.get('provider') != 'github'):
        raise ValueError('Gitpay detail does not identify the expected listing')
    url = task.get('url')
    if not isinstance(url, str) or url.rstrip('/').lower() != issue_url.rstrip('/').lower():
        raise ValueError('Gitpay detail does not match the GitHub issue')
    amount = contributor_payout(task)
    return {
        'id': listing_id, 'url': f'{BASE_URL}/#/task/{listing_id}',
        'issue_url': issue_url,
        'reward_usd': float(amount) if amount is not None and payout_ready else None,
        'payout_ready': payout_ready, 'deadline': task.get('deadline'),
        'verified_at': datetime.now(timezone.utc).isoformat(),
    }


class GitpayHunter(BaseHunter):
    source_name = 'gitpay'

    def __init__(self, *, limit: int, max_pages: int, payout_ready: bool):
        self.limit = limit
        self.max_pages = max_pages
        self.payout_ready = payout_ready
        self.errors: list[str] = []
        self.rate_limited = False

    def fetch(self) -> list[Opportunity]:
        from earn_radar.hunters.github_bounty_hunter import GitHubVerificationError, refresh_github_opportunity

        items: list[Opportunity] = []
        seen: set[int] = set()
        self.errors.clear()
        self.rate_limited = False
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            for page in range(self.max_pages):
                try:
                    response = client.get(f'{BASE_URL}/tasks/list', params={
                        'status': 'open', 'hasBounty': 'true', 'limit': self.limit, 'page': page,
                    })
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
                        raise ValueError('Invalid Gitpay list response')
                except (httpx.HTTPError, ValueError) as exc:
                    self._warn(exc)
                    self.rate_limited = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {403, 429}
                    break
                for row in payload['data'][:self.limit]:
                    if not isinstance(row, dict):
                        self._warn(ValueError('Invalid Gitpay list item'))
                        continue
                    listing_id, url = row.get('id'), row.get('url')
                    if row.get('private') is not False or row.get('not_listed') is not False:
                        continue
                    if type(listing_id) is not int or not isinstance(url, str) or not ISSUE_URL.fullmatch(url):
                        continue
                    if listing_id in seen:
                        continue
                    seen.add(listing_id)
                    try:
                        listing = read_listing(client, listing_id, url, payout_ready=self.payout_ready)
                        candidate = Opportunity(
                            source='github_bounty', external_id=f'gitpay:{listing_id}', kind='bounty',
                            title='Gitpay listing', url=url.rstrip('/'), created_at=listing['verified_at'],
                            raw_json=json.dumps({'gitpay': listing}),
                        )
                        items.append(refresh_github_opportunity(candidate, gitpay_listing=listing))
                    except (httpx.HTTPError, ValueError) as exc:
                        self._warn(exc)
                        if isinstance(exc, GitHubVerificationError) and exc.status_code in {403, 429}:
                            self.rate_limited = True
                            return items
                        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {403, 429}:
                            self.rate_limited = True
                            return items
                if len(payload['data']) < self.limit:
                    break
        return items

    def _warn(self, exc: Exception) -> None:
        detail = str(exc)
        if isinstance(exc, httpx.HTTPStatusError):
            retry_after = exc.response.headers.get('Retry-After', '')
            detail = f'HTTP {exc.response.status_code}'
            if retry_after:
                detail += f' (Retry-After: {retry_after})'
        self.errors.append(f'Gitpay: {detail}')
