"""GitHub Bounty Hunter: scans open GitHub issues with bounty/paid/reward labels."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import httpx

from earn_radar.hunters.base import BaseHunter, Opportunity

logger = logging.getLogger(__name__)

_REWARD_PATTERNS = [
    re.compile(r"\$\s?(\d+(?:,\d{3})*(?:\.\d{1,2})?)\b"),
    re.compile(r"\b(\d+(?:,\d{3})*(?:\.\d{1,2})?)\s?\$"),
    re.compile(r"\b(?:USD|usd)\s?(\d+(?:,\d{3})*(?:\.\d{1,2})?)\b"),
    re.compile(r"\b(\d+(?:,\d{3})*(?:\.\d{1,2})?)\s?(?:USD|usd)\b"),
]


_SOURCE_URL_RE = re.compile(
    r"(?:Source URL|Original|Enlace|原始链接)[^\n]*?(https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/\d+)",
    re.I,
)


def parse_reward_usd(text: str) -> float | None:
    """Extract the first positive USD reward amount from issue title/body/labels."""
    if not text:
        return None
    for pattern in _REWARD_PATTERNS:
        for match in pattern.finditer(text):
            raw = match.group(1).replace(",", "")
            try:
                val = float(raw)
                if val > 0:
                    return val
            except ValueError:
                continue
    return None


def _extract_repo_from_url(repository_url: str, html_url: str) -> str:
    if repository_url and "/repos/" in repository_url:
        return repository_url.split("/repos/", 1)[1].strip("/")
    if html_url and "github.com/" in html_url:
        parts = html_url.split("github.com/", 1)[1].split("/")
        if len(parts) >= 2:
            return f"{parts[0]}/{parts[1]}"
    return ""


class GitHubBountyHunter(BaseHunter):
    """Fetches open GitHub issues with bounty-related labels."""

    source_name = "github_bounty"
    SEARCH_URL = "https://api.github.com/search/issues"

    def __init__(
        self,
        labels: list[str] | None = None,
        per_page: int = 20,
        token: str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.labels = ["bounty", "paid", "reward"] if labels is None else labels
        self.per_page = per_page
        self.token = token if token is not None else os.getenv("GITHUB_TOKEN", "")
        self._external_client = client
        self.errors: list[str] = []

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "earn-radar/0.1.0",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def fetch(self) -> list[Opportunity]:
        results: dict[str, Opportunity] = {}
        self.errors.clear()
        client = self._external_client or httpx.Client(timeout=15.0, follow_redirects=True)
        try:
            for label in self.labels:
                query = f'is:issue is:open label:"{label}"'
                try:
                    resp = client.get(
                        self.SEARCH_URL,
                        params={
                            "q": query,
                            "sort": "created",
                            "order": "desc",
                            "per_page": self.per_page,
                        },
                        headers=self._headers(),
                    )
                    if resp.status_code != 200:
                        msg = f"GitHub search for label '{label}' returned HTTP {resp.status_code}"
                        logger.warning(msg)
                        self.errors.append(msg)
                        continue
                    data = resp.json()
                except (httpx.HTTPError, ValueError) as exc:
                    msg = f"GitHub search for label '{label}' failed: {exc}"
                    logger.warning(msg)
                    self.errors.append(msg)
                    continue

                if not isinstance(data, dict):
                    continue
                items = data.get("items") or []
                if not isinstance(items, list):
                    continue

                for item in items:
                    if not isinstance(item, dict):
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
                    label_names = [
                        lbl.get("name", "")
                        for lbl in raw_labels
                        if isinstance(lbl, dict) and lbl.get("name")
                    ]
                    reward = parse_reward_usd(f"{title}\n{' '.join(label_names)}\n{body}")
                    repo = _extract_repo_from_url(item.get("repository_url", ""), html_url)
                    results[ext_id] = Opportunity(
                        source=self.source_name,
                        external_id=ext_id,
                        kind="bounty",
                        title=title,
                        url=html_url,
                        repo_or_company=repo,
                        language=", ".join(label_names[:5]),
                        reward_usd=reward,
                        hourly_usd=None,
                        competition_count=max(0, int(item.get("comments", 0) or 0)),
                        created_at=item.get("created_at") or "",
                        raw_json=json.dumps(item, ensure_ascii=False),
                    )
        finally:
            if self._external_client is None:
                client.close()
        return list(results.values())
