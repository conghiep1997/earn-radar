"""Remote Job Hunter: fetches remote/freelance jobs from public APIs & RSS feeds."""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from earn_radar.hunters.base import BaseHunter, Opportunity

logger = logging.getLogger(__name__)

_HOURLY_RE = re.compile(
    r"(?:\$\s?(\d+(?:,\d{3})*(?:\.\d{1,2})?)|(?:USD|usd)\s?(\d+(?:,\d{3})*(?:\.\d{1,2})?))\s*(?:/\s*hr|/h\b|/hour|per hour|an hour)",
    re.I,
)
_HOURLY_RANGE_RE = re.compile(
    r"(?<![\w.,])(?P<unit>USD\s*|\$\s*)?(?P<low>\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*(?P<low_suffix>USD\s*)?(?:-|\u2013|\u2014|to)\s*"
    r"(?P<upper_unit>USD\s*|\$\s*)?(?P<high>\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*(?P<suffix>USD\s*)?(?:/\s*hr\b|/h\b|/hour\b|per hour\b|an hour\b)",
    re.I,
)


def unsafe_hourly_terms(text: str) -> bool:
    """Check identity and certainty across all published compensation evidence."""
    # Preserve explicit currency identity even for tickers outside the known
    # asset list: a prefixed DOGE/CHF dollar amount is not an implicit USD rate.
    currency_labels = re.findall(r'\b([A-Z]{2,10})\s+\$\s*\d', text)
    if any(label not in {'USD', 'PAY', 'RATE', 'SALARY'} for label in currency_labels):
        return True
    # Reject uncertain compensation and foreign currencies before extracting a
    # dollar substring (e.g. CAD $10 must never become USD 10).
    if re.search(
        r'\b(?:up to|approx(?:imately)?|estimated?|equivalent|contest|competition|prize[ -]pool|'
        r'winners?|winning|only the best|only top|not guaranteed|no guaranteed|no payment (?:is )?guaranteed|'
        r'may receive|at our discretion|'
        r'AUD|CAD|EUR|GBP|NZD|HKD|SGD|INR|JPY|CNY|CHF|RUB|VND|USDC|USDT)\b|[€£¥]|'
        r'\b(?:paid|payment|payout) in\s+(?!USD\b)\w+|'
        r'\bin\s+(?:ETH|BTC|SOL|BNB|XRP|TRX|DOGE|ADA|LINK|LTC|tokens|points|sats?)\b|'
        r'(?:^|[:\n])\s*-\s*(?:\$|USD)|(?<!\d)\.\d|\d[eE][+-]?\d', text, re.I
    ):
        return True
    return False


def parse_hourly_usd(text: str) -> float | None:
    """Extract an explicit hourly USD rate, using the floor of stated ranges."""
    text = BeautifulSoup(text, 'html.parser').get_text(' ', strip=True).replace('\u2212', '-')
    if not text or unsafe_hourly_terms(text):
        return None
    if re.search(r'\b(?:spend|spending|expenses?|cloud credits)\b|\bfor\s+(?:hosting|servers?|cloud|API|credits)\b', text, re.I):
        return None
    ranges = list(_HOURLY_RANGE_RE.finditer(text))
    values = []
    if ranges:
        for match in ranges:
            if not any(match.group(name) for name in ('unit', 'low_suffix', 'upper_unit', 'suffix')):
                return None
            low, high = (float(match.group(name).replace(',', '')) for name in ('low', 'high'))
            if low <= 0 or high < low:
                return None
            values.append(low)
        text = _HOURLY_RANGE_RE.sub('', text)
    for m in _HOURLY_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or "").replace(",", "")
        if not raw:
            continue
        try:
            val = float(raw)
            if val > 0:
                values.append(val)
            else:
                return None
        except ValueError:
            continue
    return values[0] if values and len(set(values)) == 1 else None


def _clean_html(raw: str) -> str:
    if not raw:
        return ""
    return BeautifulSoup(raw, "html.parser").get_text("\n", strip=True)


class RemoteJobHunter(BaseHunter):
    """Fetches remote/freelance jobs from RemoteOK, Remotive, We Work Remotely, and HN Hiring."""

    source_name = "remote_job"

    REMOTEOK_URL = "https://remoteok.com/api"
    REMOTIVE_URL = "https://remotive.com/api/remote-jobs"
    WWR_RSS_URL = "https://weworkremotely.com/remote-jobs.rss"
    HN_ALGOLIA_URL = "https://hn.algolia.com/api/v1/search_by_date"

    def __init__(
        self,
        providers: list[str] | None = None,
        limit_per_provider: int = 20,
        client: httpx.Client | None = None,
    ) -> None:
        self.providers = (
            ["remoteok", "remotive", "weworkremotely", "hn_hiring"]
            if providers is None
            else providers
        )
        self.limit_per_provider = limit_per_provider
        self._external_client = client
        self.errors: list[str] = []

    def fetch(self) -> list[Opportunity]:
        results: dict[tuple[str, str], Opportunity] = {}
        self.errors.clear()
        client = self._external_client or httpx.Client(
            timeout=15.0,
            follow_redirects=True,
            headers={"User-Agent": "earn-radar/0.1.0"},
        )
        try:
            for provider in self.providers:
                if provider == "remoteok":
                    batch = self._fetch_remoteok(client)
                elif provider == "remotive":
                    batch = self._fetch_remotive(client)
                elif provider == "weworkremotely":
                    batch = self._fetch_wwr(client)
                elif provider == "hn_hiring":
                    batch = self._fetch_hn_hiring(client)
                else:
                    msg = f"Unknown remote job provider: {provider}"
                    logger.warning(msg)
                    self.errors.append(msg)
                    continue
                for opp in batch:
                    results.setdefault((opp.source, opp.external_id), opp)
        finally:
            if self._external_client is None:
                client.close()
        return list(results.values())

    def _fetch_remoteok(self, client: httpx.Client) -> list[Opportunity]:
        try:
            resp = client.get(self.REMOTEOK_URL)
            if resp.status_code != 200:
                self.errors.append(f"remoteok returned HTTP {resp.status_code}")
                return []
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            self.errors.append(f"remoteok failed: {exc}")
            return []

        if not isinstance(data, list):
            return []
        items: list[Opportunity] = []
        for row in data:
            if not isinstance(row, dict) or not row.get("id") or not row.get("position"):
                continue
            ext_id = str(row["id"]).strip()
            title = str(row["position"]).strip()
            if not ext_id or not title:
                continue
            raw_url = str(row.get("url") or "").strip()
            if raw_url.startswith("/"):
                url = f"https://remoteok.com{raw_url}"
            elif raw_url:
                url = raw_url
            else:
                url = f"https://remoteok.com/remote-jobs/{ext_id}"
            tags = row.get("tags") or []
            lang = ", ".join(str(t) for t in tags[:5]) if isinstance(tags, list) else ""
            desc = _clean_html(row.get("description") or "")
            items.append(
                Opportunity(
                    source="remoteok",
                    external_id=ext_id,
                    kind="job",
                    title=title,
                    url=url,
                    repo_or_company=str(row.get("company") or ""),
                    language=lang,
                    reward_usd=None,
                    hourly_usd=parse_hourly_usd(desc),
                    competition_count=0,
                    created_at=str(row.get("date") or ""),
                    raw_json=json.dumps(row, ensure_ascii=False),
                )
            )
            if len(items) >= self.limit_per_provider:
                break
        return items

    def _fetch_remotive(self, client: httpx.Client) -> list[Opportunity]:
        try:
            resp = client.get(self.REMOTIVE_URL, params={"limit": self.limit_per_provider})
            if resp.status_code != 200:
                self.errors.append(f"remotive returned HTTP {resp.status_code}")
                return []
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            self.errors.append(f"remotive failed: {exc}")
            return []

        jobs = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(jobs, list):
            return []
        items: list[Opportunity] = []
        for row in jobs[: self.limit_per_provider]:
            if not isinstance(row, dict):
                continue
            raw_id = row.get("id")
            title = str(row.get("title") or "").strip()
            url = str(row.get("url") or "").strip()
            if raw_id is None or not str(raw_id).strip() or not title or not url:
                continue
            salary_text = row.get("salary") or ""
            desc = _clean_html(row.get("description") or "")
            tags = row.get("tags") or []
            lang = ", ".join(str(t) for t in tags[:5]) if isinstance(tags, list) else ""
            items.append(
                Opportunity(
                    source="remotive",
                    external_id=str(raw_id).strip(),
                    kind="job",
                    title=title,
                    url=url,
                    repo_or_company=str(row.get("company_name") or ""),
                    language=lang,
                    reward_usd=None,
                    hourly_usd=parse_hourly_usd(salary_text or desc),
                    competition_count=0,
                    created_at=str(row.get("publication_date") or ""),
                    raw_json=json.dumps(row, ensure_ascii=False),
                )
            )
        return items

    def _fetch_wwr(self, client: httpx.Client) -> list[Opportunity]:
        try:
            resp = client.get(self.WWR_RSS_URL)
            if resp.status_code != 200:
                self.errors.append(f"weworkremotely returned HTTP {resp.status_code}")
                return []
            root = ET.fromstring(resp.text)
        except (httpx.HTTPError, ET.ParseError) as exc:
            self.errors.append(f"weworkremotely failed: {exc}")
            return []

        items: list[Opportunity] = []
        for node in root.findall("./channel/item")[: self.limit_per_provider]:
            title = (node.findtext("title") or "").strip()
            link = (node.findtext("link") or "").strip()
            guid = (node.findtext("guid") or link).strip()
            if not guid or not title or not link:
                continue
            pub_date = (node.findtext("pubDate") or "").strip()
            desc = _clean_html(node.findtext("description") or "")
            company = ""
            if ":" in title:
                company, title = [part.strip() for part in title.split(":", 1)]
            if not title:
                continue
            items.append(
                Opportunity(
                    source="weworkremotely",
                    external_id=guid,
                    kind="job",
                    title=title,
                    url=link,
                    repo_or_company=company,
                    language="",
                    reward_usd=None,
                    hourly_usd=parse_hourly_usd(desc),
                    competition_count=0,
                    created_at=pub_date,
                    raw_json=json.dumps(
                        {
                            "title": title,
                            "company": company,
                            "link": link,
                            "guid": guid,
                            "pubDate": pub_date,
                            "description": desc,
                        },
                        ensure_ascii=False,
                    ),
                )
            )
        return items

    def _fetch_hn_hiring(self, client: httpx.Client) -> list[Opportunity]:
        try:
            resp = client.get(
                self.HN_ALGOLIA_URL,
                params={
                    "query": "hiring remote",
                    "tags": "comment",
                    "hitsPerPage": self.limit_per_provider,
                },
            )
            if resp.status_code != 200:
                self.errors.append(f"hn_hiring returned HTTP {resp.status_code}")
                return []
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            self.errors.append(f"hn_hiring failed: {exc}")
            return []

        hits = data.get("hits") if isinstance(data, dict) else None
        if not isinstance(hits, list):
            return []
        items: list[Opportunity] = []
        for hit in hits[: self.limit_per_provider]:
            if not isinstance(hit, dict):
                continue
            obj_id = str(hit.get("objectID") or "").strip()
            text = _clean_html(hit.get("comment_text") or "")
            if not obj_id or not text:
                continue
            first_line = text.splitlines()[0][:120].strip()
            if not first_line:
                continue
            items.append(
                Opportunity(
                    source="hn_hiring",
                    external_id=obj_id,
                    kind="job",
                    title=first_line,
                    url=f"https://news.ycombinator.com/item?id={obj_id}",
                    repo_or_company=str(hit.get("author") or "HN"),
                    language="",
                    reward_usd=None,
                    hourly_usd=parse_hourly_usd(text),
                    competition_count=0,
                    created_at=str(hit.get("created_at") or ""),
                    raw_json=json.dumps(hit, ensure_ascii=False),
                )
            )
        return items
