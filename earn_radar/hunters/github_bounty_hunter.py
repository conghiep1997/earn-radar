"""Discover open GitHub issues through labels and explicit payout/provider searches."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from earn_radar.hunters.base import BaseHunter, Opportunity
from earn_radar.qualification import extract_evidence, parse_reward

logger = logging.getLogger(__name__)

_SOURCE_URL_RE = re.compile(
    r"(?:Source URL|Original|Enlace|原始链接)[^\n]*?(?:\n[ \t]*)?(https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/\d+)",
    re.I,
)


def parse_reward_usd(text: str) -> float | None:
    amount, currency, payout, confirmed = parse_reward(text)
    return amount if confirmed and payout == "fixed" and currency == "USD" else None


def _extract_repo_from_url(repository_url: str, html_url: str) -> str:
    if repository_url and "/repos/" in repository_url:
        return repository_url.split("/repos/", 1)[1].strip("/")
    if html_url and "github.com/" in html_url:
        parts = html_url.split("github.com/", 1)[1].split("/")
        if len(parts) >= 2:
            return f"{parts[0]}/{parts[1]}"
    return ""


class GitHubBountyHunter(BaseHunter):
    """Fetches bounded pages of open issues across label and payout searches."""

    source_name = "github_bounty"
    SEARCH_URL = "https://api.github.com/search/issues"
    SEARCH_REQUEST_INTERVAL_SECONDS = 2.1
    RATE_LIMIT_WAIT_BUDGET_SECONDS = 300.0

    def __init__(
        self,
        labels: list[str] | None = None,
        per_page: int = 50,
        token: str | None = None,
        client: httpx.Client | None = None,
        queries: list[str] | None = None,
        max_pages: int = 2,
    ) -> None:
        self.labels = ["bounty", "reward"] if labels is None else labels
        if not 1 <= per_page <= 100 or not 1 <= max_pages <= 10:
            raise ValueError("GitHub per_page must be 1..100 and max_pages must be 1..10")
        self.per_page = per_page
        self.max_pages = min(max_pages, 1000 // per_page)
        self.queries = [] if queries is None else queries
        if len(self.queries) > 20:
            raise ValueError("GitHub supports at most 20 additional discovery queries")
        self.token = token if token is not None else os.getenv("GITHUB_TOKEN", "")
        self._external_client = client
        self.errors: list[str] = []
        self._rate_limited = False
        self._rate_limit_wait_used = 0.0
        self._last_search_request_at: float | None = None

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "earn-radar/0.1.0",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _safe_error_text(self, value: str, *, limit: int) -> str:
        printable = "".join(character if character.isprintable() else " " for character in value)
        token = self.token.strip()
        if token:
            printable = printable.replace(token, "[redacted]")
        return " ".join(printable.split())[:limit]

    def _http_error_detail(self, response: httpx.Response) -> str:
        """Keep GitHub's reason and rate-limit evidence in the scan report."""
        details = [f"HTTP {response.status_code}"]
        payload = None
        if len(response.content) <= 8192:
            try:
                payload = json.loads(response.content)
            except (ValueError, RecursionError):
                payload = None
        if isinstance(payload, dict) and isinstance(payload.get("message"), str):
            message = self._safe_error_text(payload["message"], limit=240)
            if message:
                details.append(message)

        headers = (
            "x-ratelimit-resource",
            "x-ratelimit-remaining",
            "x-ratelimit-reset",
            "retry-after",
            "x-accepted-github-permissions",
        )
        metadata = [
            f"{name}={self._safe_error_text(value, limit=120)}"
            for name in headers
            if (value := response.headers.get(name))
        ]
        if metadata:
            details.append(f"({', '.join(metadata)})")
        return ": ".join(details[:1]) + (f": {' '.join(details[1:])}" if len(details) > 1 else "")

    def _is_rate_limit_response(self, response: httpx.Response) -> bool:
        if response.status_code == 429 or response.headers.get("retry-after"):
            return True
        if response.headers.get("x-ratelimit-remaining") == "0":
            return True
        if len(response.content) > 8192:
            return False
        try:
            payload = response.json()
        except (ValueError, RecursionError):
            return False
        message = payload.get("message") if isinstance(payload, dict) else None
        return isinstance(message, str) and "rate limit" in message.casefold()

    def _rate_limit_wait_seconds(
        self, response: httpx.Response, *, minimum_seconds: float = 0.0,
    ) -> float:
        waits: list[float] = []
        retry_after = response.headers.get("retry-after")
        if retry_after:
            try:
                delay = float(retry_after)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
                except (OverflowError, TypeError, ValueError):
                    delay = math.nan
            if math.isfinite(delay) and delay >= 0:
                waits.append(delay)

        if response.headers.get("x-ratelimit-remaining") == "0":
            try:
                reset_at = float(response.headers["x-ratelimit-reset"])
            except (KeyError, ValueError):
                reset_at = math.nan
            if math.isfinite(reset_at):
                delay = reset_at - time.time()
                if delay > 0:
                    waits.append(delay)

        return max(minimum_seconds, max(waits, default=60.0))

    def _search_queries(self) -> list[str]:
        """Always scope additional search fragments to open issues."""
        # Spend the search budget on targeted discoveries before broad labels.
        fragments = self.queries + [
            f'label:"{label}"' for label in self.labels if label.strip().casefold() != 'paid'
        ]
        return list(dict.fromkeys(
            f'is:issue is:open -label:"paid" {fragment.strip()}'
            for fragment in fragments if fragment.strip()
        ))

    def _warn(self, message: str) -> None:
        logger.warning(message)
        self.errors.append(message)

    def _pace_search_request(self) -> None:
        now = time.monotonic()
        if self._last_search_request_at is not None:
            delay = self.SEARCH_REQUEST_INTERVAL_SECONDS - (now - self._last_search_request_at)
            if delay > 0:
                time.sleep(delay)
                now = time.monotonic()
        self._last_search_request_at = now

    def _fetch_page(self, client: httpx.Client, query: str, page: int) -> tuple[list[dict], bool]:
        context = f"GitHub search '{query}' page {page}"
        try:
            for attempt in range(3):
                self._pace_search_request()
                resp = client.get(
                    self.SEARCH_URL,
                    params={"q": query, "sort": "updated", "order": "desc",
                            "per_page": self.per_page, "page": page},
                    headers=self._headers(),
                )
                if resp.status_code == 200:
                    break
                if resp.status_code in {403, 429}:
                    self._rate_limited = True
                    if attempt < 2 and self._is_rate_limit_response(resp):
                        delay = self._rate_limit_wait_seconds(
                            resp, minimum_seconds=60.0 * (2 ** attempt) if attempt else 0.0,
                        )
                        remaining_budget = self.RATE_LIMIT_WAIT_BUDGET_SECONDS - self._rate_limit_wait_used
                        if delay <= remaining_budget:
                            logger.warning("GitHub search rate limited; retrying after %.1f seconds", delay)
                            time.sleep(delay)
                            self._rate_limit_wait_used += delay
                            self._rate_limited = False
                            continue
                        detail = self._http_error_detail(resp)
                        detail += (
                            f"; retry deferred because the required wait exceeds the "
                            f"{self.RATE_LIMIT_WAIT_BUDGET_SECONDS:g}s per-scan wait budget"
                        )
                        raise ValueError(detail)
                raise ValueError(self._http_error_detail(resp))
            data = resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("malformed search response")
        except (httpx.HTTPError, ValueError) as exc:
            self._warn(f"{context} failed: {exc}")
            return [], False

        batch = data["items"]
        items = [item for item in batch if (
            isinstance(item, dict)
            and isinstance(item.get("title"), str)
            and isinstance(item.get("html_url"), str)
            and isinstance(item.get("body") or "", str)
            and isinstance(item.get("repository_url") or "", str)
            and isinstance(item.get("created_at") or "", str)
            and isinstance(item.get("state", ""), str)
            and isinstance(item.get("labels", []), list)
            and type(item.get("comments", 0)) is int
        )]
        if len(items) < len(batch):
            # Preserve usable rows and use the original page length for pagination.
            self._warn(f"{context} skipped {len(batch) - len(items)} malformed search items")
        if data.get("incomplete_results") is True:
            self._warn(f"{context} returned incomplete results")
            return items, False
        total = data.get("total_count")
        more = bool(items) and len(batch) >= self.per_page and (
            not isinstance(total, int) or total > page * self.per_page
        )
        return items, more

    def _search_items(self, client: httpx.Client) -> Iterator[dict]:
        queries = self._search_queries()
        for page in range(1, self.max_pages + 1):
            next_queries = []
            for query in queries:
                batch, more = self._fetch_page(client, query, page)
                yield from batch
                if self._rate_limited:
                    return
                if more:
                    next_queries.append(query)
            if not next_queries:
                break
            queries = next_queries

    def fetch(self) -> list[Opportunity]:
        results: dict[str, Opportunity] = {}
        self.errors.clear()
        self._rate_limited = False
        self._rate_limit_wait_used = 0.0
        self._last_search_request_at = None
        client = self._external_client or httpx.Client(timeout=15.0, follow_redirects=True)
        try:
            for item in self._search_items(client):
                if "pull_request" in item or item.get("state") == "closed":
                    continue
                ext_id = str(item.get("id") or item.get("html_url") or "").strip()
                title = (item.get("title") or "").strip()
                html_url = (item.get("html_url") or "").strip()
                if not ext_id or not title or not html_url or ext_id in results:
                    continue
                body = item.get("body") or ""
                src_match = _SOURCE_URL_RE.search(body)
                if src_match:
                    html_url = src_match.group(1).strip()
                raw_labels = item.get("labels") or []
                if any(
                    str(label.get("name", "") if isinstance(label, dict) else label).strip().casefold() == "paid"
                    for label in raw_labels
                ):
                    continue
                label_names = [
                    lbl.get("name", "")
                    for lbl in raw_labels
                    if isinstance(lbl, dict) and isinstance(lbl.get("name"), str) and lbl.get("name")
                ]
                reward = parse_reward_usd(f"{title}\n{' '.join(label_names)}\n{body}")
                repo = _extract_repo_from_url("" if src_match else item.get("repository_url", ""), html_url)
                results[ext_id] = extract_evidence(Opportunity(
                    source=self.source_name,
                    external_id=ext_id,
                    kind="bounty",
                    title=title,
                    url=html_url,
                    repo_or_company=repo,
                    language=", ".join(label_names[:5]),
                    reward_usd=reward,
                    hourly_usd=None,
                    competition_count=max(0, item.get("comments", 0)),
                    created_at=item.get("created_at") or "",
                    raw_json=json.dumps({key: value for key, value in item.items() if key != 'gitpay'}, ensure_ascii=False),
                ))
                # A mirror's OPEN state does not establish the upstream state.
                if not src_match and item.get("state") in {"open", "closed"}:
                    results[ext_id].verified_at = datetime.now(timezone.utc).isoformat()
                elif src_match:
                    results[ext_id].source_state = "unknown"
                canonical = html_url.rstrip("/").lower()
                previous = next((v for k, v in results.items() if k != ext_id and v.url.rstrip("/").lower() == canonical), None)
                if previous:
                    if not src_match and previous.source_state == "unknown":
                        previous.duplicate_of = html_url
                    else:
                        results[ext_id].duplicate_of = html_url
        finally:
            if self._external_client is None:
                client.close()
        return list(results.values())


_ISSUE_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/(\d+)/?$")


class GitHubVerificationError(ValueError):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class GitHubPullRequestCandidate(GitHubVerificationError):
    """GitHub returned a pull request through its issues endpoint."""


def verification_summary(exc: ValueError) -> str:
    if isinstance(exc, GitHubVerificationError) and exc.status_code is not None:
        return f'HTTP {exc.status_code}'
    return 'request failed or issue data was invalid'


def refresh_github_opportunity(
    opp: Opportunity, client: httpx.Client | None = None, *, gitpay_listing: dict | None = None,
    check_availability: bool = False,
) -> Opportunity:
    """Fetch the canonical issue and replace all stale qualification evidence.

    Failure raises ValueError before any prep side effects can occur. Search or
    mirror metadata is never used as proof that the original issue is open.
    """
    match = _ISSUE_URL.fullmatch(opp.url)
    if not match:
        raise ValueError("Cannot verify a canonical GitHub issue URL")
    owner, repo, number = match.groups()
    own_client = client is None
    connection = client or httpx.Client(timeout=15.0, follow_redirects=False)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "earn-radar/0.1.0"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = connection.get(
            f"https://api.github.com/repos/{owner}/{repo}/issues/{number}", headers=headers, follow_redirects=False,
        )
        redirected = False
        for _ in range(3):
            if not response.has_redirect_location:
                break
            try:
                location = response.url.join(response.headers['Location'])
            except httpx.InvalidURL as exc:
                raise GitHubVerificationError('Invalid GitHub issue redirect', status_code=response.status_code) from exc
            if (location.scheme != 'https' or location.host != 'api.github.com'
                    or location.port not in {None, 443} or location.userinfo
                    or not re.fullmatch(r'/(?:repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+|repositories/\d+)/issues/\d+', location.path)):
                raise GitHubVerificationError('Unexpected GitHub issue redirect', status_code=response.status_code)
            response = connection.get(location, headers=headers, follow_redirects=False)
            redirected = True
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict) and 'pull_request' in payload:
            raise GitHubPullRequestCandidate('GitHub returned a pull request instead of an issue')
        if not isinstance(payload, dict) or payload.get('state') not in {'open', 'closed'}:
            raise ValueError("GitHub issue response is missing a valid issue state")
        canonical_url = opp.url
        if redirected:
            canonical_url = payload.get('html_url')
            canonical = _ISSUE_URL.fullmatch(canonical_url) if isinstance(canonical_url, str) else None
            if canonical is None:
                raise ValueError('Redirected issue is missing a canonical GitHub URL')
            owner, repo, number = canonical.groups()
        raw_payload = dict(payload)
        raw_payload.pop('gitpay', None)
        if check_availability and payload['state'] == 'open':
            if payload.get('locked') is True:
                raise GitHubVerificationError('Locked issue needs availability verification')
            timeline = connection.get(
                f'https://api.github.com/repos/{owner}/{repo}/issues/{number}/timeline',
                headers=headers, params={'per_page': 100}, follow_redirects=False,
            )
            timeline.raise_for_status()
            events = timeline.json()
            if not isinstance(events, list) or 'next' in timeline.links:
                raise GitHubVerificationError('Task availability needs complete timeline verification')
            for event in events:
                if not isinstance(event, dict) or not isinstance(event.get('event'), str):
                    raise GitHubVerificationError('Task availability timeline is invalid')
                if event['event'] == 'commented' and re.search(
                    r'(?im)^\s*/(?:claim|start)(?:\s|$)', str(event.get('body') or ''),
                ):
                    raise GitHubVerificationError('Task claim needs current availability verification')
                if event['event'] == 'connected':
                    raise GitHubVerificationError('Linked submission needs current scope verification')
                if event['event'] != 'cross-referenced':
                    continue
                source = event.get('source')
                issue = source.get('issue') if isinstance(source, dict) else None
                if not isinstance(issue, dict) or issue.get('state') not in {'open', 'closed'}:
                    raise GitHubVerificationError('Related submission state is unverified')
                if 'pull_request' in issue and issue['state'] == 'open':
                    raise GitHubVerificationError(
                        f"Open related pull request needs scope comparison: {issue.get('html_url', '')}"
                    )
        if payload['state'] == 'open':
            from earn_radar.hunters.gitpay_hunter import read_listing, stored_listing

            prior_gitpay = stored_listing(opp)
            if gitpay_listing is None and prior_gitpay is not None:
                with httpx.Client(timeout=15, follow_redirects=False) as gitpay_client:
                    gitpay_listing = read_listing(
                        gitpay_client, prior_gitpay.get('id'), prior_gitpay.get('issue_url') or opp.url,
                        payout_ready=prior_gitpay.get('payout_ready') is True,
                    )
            if gitpay_listing is not None:
                gitpay_listing = dict(gitpay_listing)
                timeline = connection.get(
                    f'https://api.github.com/repos/{owner}/{repo}/issues/{number}/timeline',
                    headers=headers, params={'per_page': 100},
                )
                if timeline.status_code in {403, 429}:
                    timeline.raise_for_status()
                gitpay_listing['open_pr_count'] = None
                try:
                    events = timeline.json() if timeline.is_success else None
                except ValueError:
                    events = None
                if isinstance(events, list):
                    open_prs = set()
                    complete = 'next' not in timeline.links
                    for event in events:
                        if not isinstance(event, dict) or not isinstance(event.get('event'), str):
                            complete = False
                            continue
                        if event['event'] != 'cross-referenced':
                            continue
                        source = event.get('source')
                        issue = source.get('issue') if isinstance(source, dict) else None
                        if (not isinstance(issue, dict) or issue.get('state') not in {'open', 'closed'}
                                or not isinstance(issue.get('html_url'), str) or not issue['html_url']):
                            complete = False
                            continue
                        if issue.get('pull_request') and issue['state'] == 'open':
                            open_prs.add(issue['html_url'])
                    if len(open_prs) > 2 or complete:
                        gitpay_listing['open_pr_count'] = len(open_prs)
                raw_payload['gitpay'] = gitpay_listing
        try:
            candidate_metadata = json.loads(opp.raw_json).get('issuehunt')
        except (AttributeError, TypeError, ValueError):
            candidate_metadata = None
        if isinstance(candidate_metadata, dict) and candidate_metadata.get('funded') is True:
            raw_payload['issuehunt'] = candidate_metadata
        fresh = Opportunity(
            id=opp.id, source=opp.source, external_id=str(payload.get('id') or opp.external_id), kind=opp.kind,
            title=payload.get('title') or opp.title, url=canonical_url,
            repo_or_company=f"{owner}/{repo}",
            language=", ".join(label.get('name', '') for label in payload.get('labels', []) if isinstance(label, dict)),
            created_at=payload.get('created_at') or opp.created_at,
            raw_json=json.dumps(raw_payload), status=opp.status, duplicate_of=opp.duplicate_of,
        )
        result = extract_evidence(fresh)
        result.verified_at = datetime.now(timezone.utc).isoformat()
        return result
    except GitHubVerificationError:
        raise
    except httpx.HTTPStatusError as exc:
        detail = "Unable to verify current GitHub issue terms/state"
        if exc.request.url.host == 'gitpay.me':
            detail = 'Unable to verify current Gitpay payout'
        if retry_after := exc.response.headers.get('Retry-After'):
            detail += f' (Retry-After: {retry_after})'
        raise GitHubVerificationError(detail,
                                      status_code=exc.response.status_code) from exc
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise GitHubVerificationError("Unable to verify current GitHub issue terms/state") from exc
    finally:
        if own_client:
            connection.close()
