"""Discover funded GitHub issues listed by IssueHunt."""

from __future__ import annotations

import json
import os
import re
from decimal import Decimal, InvalidOperation

import httpx
from bs4 import BeautifulSoup

from earn_radar.hunters.base import BaseHunter, Opportunity
from earn_radar.hunters.github_bounty_hunter import (
    GitHubPullRequestCandidate, GitHubVerificationError, refresh_github_opportunity, verification_summary,
)

BOARD_URL = "https://oss.issuehunt.io/issues"
_ISSUE_PATH = re.compile(r"^/r/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/(\d+)/?$")
_USD_AMOUNT = re.compile(r"\$\s*([\d,]+(?:\.\d{1,2})?)")


class IssueHuntHunter(BaseHunter):
    """Treat IssueHunt rows as candidate funding pools, not guaranteed shares."""

    source_name = "issuehunt"

    def __init__(
        self,
        limit: int = 20,
        min_bounty_usd: float = 0.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.limit = max(1, min(limit, 100))
        self.min_bounty_usd = max(0.0, min_bounty_usd)
        self._external_client = client
        self.errors: list[str] = []

    def _listing(self, card) -> tuple[str, str, float] | None:
        text = card.get_text(" ", strip=True)
        funded_badge = next(
            (badge for badge in card.select(".badge") if badge.get_text(" ", strip=True).casefold() == "funded"),
            None,
        )
        if funded_badge is None:
            return None
        issue_link = next(
            (link for link in card.select('a[href^="/r/"]') if _ISSUE_PATH.fullmatch(link.get("href", ""))),
            None,
        )
        price_node = card.select_one(".text-center .strong")
        amount_match = _USD_AMOUNT.search(price_node.get_text(" ", strip=True)) if price_node else None
        if issue_link is None or amount_match is None:
            return None
        try:
            amount = Decimal(amount_match.group(1).replace(",", ""))
        except InvalidOperation:
            return None
        if not amount.is_finite() or amount <= 0 or amount < Decimal(str(self.min_bounty_usd)):
            return None
        match = _ISSUE_PATH.fullmatch(issue_link["href"])
        assert match is not None
        owner, repo, number = match.groups()
        url = f"https://github.com/{owner}/{repo}/issues/{number}"
        return issue_link.get_text(" ", strip=True), url, float(amount)

    def fetch(self) -> list[Opportunity]:
        self.errors.clear()
        client = self._external_client or httpx.Client(timeout=20.0, follow_redirects=False)
        results: dict[str, Opportunity] = {}
        seen_urls: set[str] = set()
        try:
            for page in range(1, 6):
                try:
                    response = client.get(BOARD_URL, params={"page": page})
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    self.errors.append(f"IssueHunt board page {page} could not be fetched: {type(exc).__name__}")
                    break

                soup = BeautifulSoup(response.text, "html.parser")
                cards = soup.select(".list-group-item")
                if not cards:
                    if page == 1:
                        self.errors.append("IssueHunt board returned no readable listing cards")
                    break
                for card in cards:
                    listing = self._listing(card)
                    if listing is None:
                        continue
                    title, url, pool_usd = listing
                    identity = url.lower()
                    if identity in seen_urls:
                        continue
                    seen_urls.add(identity)
                    metadata = {
                        "funded": True,
                        "pool_usd": pool_usd,
                        "share_confirmed": False,
                        "listing_url": f"{BOARD_URL}?page={page}",
                    }
                    candidate = Opportunity(
                        source="github_bounty",
                        external_id=identity,
                        kind="bounty",
                        title=title or "IssueHunt funded issue",
                        url=url,
                        created_at="",
                        raw_json=json.dumps({"issuehunt": metadata}, ensure_ascii=False),
                    )
                    try:
                        verified = refresh_github_opportunity(candidate, client)
                    except GitHubPullRequestCandidate:
                        continue
                    except ValueError as exc:
                        # Unavailable board candidates cannot qualify. Check again
                        # on future scans without treating a 404 as a source outage.
                        if isinstance(exc, GitHubVerificationError) and exc.status_code == 404:
                            continue
                        self.errors.append(f"IssueHunt issue could not be verified ({verification_summary(exc)}): {url}")
                        if isinstance(exc, GitHubVerificationError) and exc.status_code in {403, 429}:
                            self.errors.append("GitHub rate limit reached while verifying IssueHunt issues")
                            return list(results.values())
                        continue
                    if verified.source_state != "open":
                        continue
                    results[verified.external_id] = verified
                    if len(results) >= self.limit:
                        return list(results.values())
            return list(results.values())
        finally:
            if self._external_client is None:
                client.close()

    def fetch_funded_candidates(self) -> list[Opportunity]:
        """Find public, writable projects with a funded issue for manual review."""
        candidates = self.fetch()
        client = self._external_client or httpx.Client(timeout=15.0, follow_redirects=False)
        headers = {"Accept": "application/vnd.github+json"}
        if token := os.getenv("GITHUB_TOKEN", "").strip():
            headers["Authorization"] = f"Bearer {token}"
        writable: dict[str, bool] = {}
        results = []
        try:
            for candidate in candidates:
                repo = candidate.repo_or_company
                if candidate.upfront_cost is True or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
                    continue
                key = repo.casefold()
                if key not in writable:
                    writable[key] = False
                    try:
                        response = client.get(f"https://api.github.com/repos/{repo}", headers=headers, follow_redirects=False)
                        response.raise_for_status()
                        payload = response.json()
                        writable[key] = isinstance(payload, dict) and all(
                            payload.get(field) is False for field in ("archived", "disabled", "private")
                        )
                    except httpx.HTTPStatusError as exc:
                        status = exc.response.status_code
                        if status != 404:
                            self.errors.append(f"IssueHunt repository {repo} could not be verified (HTTP {status})")
                        if status in {403, 429}:
                            break
                    except (httpx.RequestError, ValueError):
                        self.errors.append(f"IssueHunt repository {repo} could not be verified")
                if writable[key]:
                    results.append(candidate)
            return results
        finally:
            if self._external_client is None:
                client.close()
