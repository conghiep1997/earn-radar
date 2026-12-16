"""Remote Job Hunter: fetches remote/freelance jobs from public APIs & RSS feeds."""

from __future__ import annotations

import json
import logging
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from earn_radar.hunters.base import BaseHunter, Opportunity

logger = logging.getLogger(__name__)

_HOURLY_RE = re.compile(
    r"(?:(?P<unit>\$|\bUSD)\s*(?P<prefix_amount>\d+(?:,\d{3})*(?:\.\d{1,2})?)|"
    r"(?<![\w.,])(?P<suffix_amount>\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*USD\b)\s*"
    r"(?:/\s*(?:hr|h|hour)|per hour|an hour)\b",
    re.I,
)
_HOURLY_RANGE_RE = re.compile(
    r"(?<![\w.,])(?P<unit>USD\s*|\$\s*)?(?P<low>\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*(?P<low_suffix>USD\s*)?(?:-|\u2013|\u2014|to)\s*"
    r"(?P<upper_unit>USD\s*|\$\s*)?(?P<high>\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*(?P<suffix>USD\s*)?"
    r"(?:/\s*(?:hr|h|hour)|per hour|an hour)\b",
    re.I,
)
_NON_HOURLY_PAY_RE = re.compile(
    r'(?:(?:\bUSD|\$)\s*\d[\d,.]*|\b\d[\d,.]*\s*USD)\s*'
    r'(?:/\s*|per\s+|a\s+|an\s+)(?:day|week|fortnight|month|year|annum)\b', re.I,
)


def parse_jobicy_hourly_usd(row: dict, description: str) -> float | None:
    """Validate Jobicy's structured salary and return the USD hourly floor."""
    if row.get('salaryPeriod') != 'hourly' or row.get('salaryCurrency') != 'USD':
        return None
    low, high = row.get('salaryMin'), row.get('salaryMax')
    if type(low) not in (int, float) or not 0 < low <= sys.float_info.max:
        return None
    if high is not None and (type(high) not in (int, float) or not low <= high <= sys.float_info.max):
        return None
    if _NON_HOURLY_PAY_RE.search(description):
        return None
    if (_HOURLY_RE.search(description) or _HOURLY_RANGE_RE.search(description)) and parse_hourly_usd(description) != low:
        return None
    return float(low)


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
        r'\b(?:A|AU|C|CA|NZ|HK|S|SG|R)\$\s*\d|'
        r'\b(?:paid|payment|payout) in\s+(?!USD\b)\w+|'
        r'\bin\s+(?:ETH|BTC|SOL|BNB|XRP|TRX|DOGE|ADA|LINK|LTC|tokens|points|sats?)\b|'
        r'(?:^|[:\n])\s*-\s*(?:\$|USD)|(?<!\d)\.\d|\d[eE][+-]?\d', text, re.I
    ):
        return True
    return False


def parse_hourly_usd(text: str, *, explicit_currency: bool = False) -> float | None:
    """Extract an explicit hourly USD rate, using the floor of stated ranges."""
    text = BeautifulSoup(text, 'html.parser').get_text(' ', strip=True).replace('\u2212', '-')
    text = re.sub(r'\bUS\$\s*', 'USD ', text, flags=re.I)
    if not text or unsafe_hourly_terms(text):
        return None
    if re.search(r'\b(?:spend|spending|expenses?|cloud credits)\b|\bfor\s+(?:hosting|servers?|cloud|API|credits)\b', text, re.I):
        return None
    ranges = list(_HOURLY_RANGE_RE.finditer(text))
    values = []
    if ranges:
        for match in ranges:
            units = [match.group(name) for name in ('unit', 'low_suffix', 'upper_unit', 'suffix')]
            if not any(units) or (explicit_currency and not any(unit and unit.strip().upper() == 'USD' for unit in units)):
                return None
            low, high = (float(match.group(name).replace(',', '')) for name in ('low', 'high'))
            if low <= 0 or high < low or text[:match.start()].rstrip().endswith('-'):
                return None
            values.append(low)
        text = _HOURLY_RANGE_RE.sub('', text)
    for match in _HOURLY_RE.finditer(text):
        has_explicit_currency = (match.group('unit') or 'USD').upper() == 'USD'
        if (explicit_currency and not has_explicit_currency) or text[:match.start()].rstrip().endswith('-'):
            return None
        raw = (match.group('prefix_amount') or match.group('suffix_amount')).replace(',', '')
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
    """Fetch remote jobs and contracts from public job feeds."""

    source_name = "remote_job"

    REMOTEOK_URL = "https://remoteok.com/api"
    REMOTIVE_URL = "https://remotive.com/api/remote-jobs"
    WWR_RSS_URL = "https://weworkremotely.com/remote-jobs.rss"
    HN_ALGOLIA_URL = "https://hn.algolia.com/api/v1/search_by_date"
    JOBICY_URL = "https://jobicy.com/api/jobs"
    LEVER_BOARDS = (
        ("weloglobal", "https://api.lever.co/v0/postings/weloglobal", "https://jobs.lever.co/weloglobal/"),
        ("lionbridge", "https://api.eu.lever.co/v0/postings/lionbridge", "https://jobs.eu.lever.co/lionbridge/"),
        ("rws", "https://api.lever.co/v0/postings/rws", "https://jobs.lever.co/rws/"),
    )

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
                elif provider == "jobicy":
                    batch = self._fetch_jobicy(client)
                elif provider == "lever":
                    batch = self._fetch_lever(client)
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

    def _fetch_jobicy(self, client: httpx.Client) -> list[Opportunity]:
        """Discover across roles and locations; retain source eligibility for review."""
        try:
            response = client.get(self.JOBICY_URL, params={
                'count': 100,
            })
            if response.status_code != 200:
                self.errors.append(f'jobicy returned HTTP {response.status_code}')
                return []
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            self.errors.append(f'jobicy failed: {exc}')
            return []

        jobs = data.get('jobs') if isinstance(data, dict) and data.get('success') is True else None
        if not isinstance(jobs, list):
            self.errors.append('jobicy returned an invalid jobs response')
            return []
        items: dict[int, Opportunity] = {}
        for row in jobs:
            if not isinstance(row, dict):
                continue
            job_id, title, url = row.get('id'), row.get('jobTitle'), row.get('url')
            if type(job_id) is not int or job_id <= 0 or job_id in items or not isinstance(title, str) or not title.strip():
                continue
            if not isinstance(url, str) or not re.fullmatch(r'https://jobicy\.com/jobs/[a-zA-Z0-9-]+/?', url):
                continue
            items[job_id] = Opportunity(
                source='jobicy', external_id=str(job_id), kind='job', title=title.strip(), url=url,
                repo_or_company=str(row.get('companyName') or ''), created_at=str(row.get('pubDate') or ''),
                raw_json=json.dumps(row, ensure_ascii=False),
            )
            if len(items) >= self.limit_per_provider:
                break
        return list(items.values())

    def _fetch_lever(self, client: httpx.Client) -> list[Opportunity]:
        """Fetch remote listings across locations from public Lever APIs."""
        items: list[Opportunity] = []
        for site, api_url, hosted_url_prefix in self.LEVER_BOARDS:
            try:
                response = client.get(api_url, params={"mode": "json"})
                if response.status_code != 200:
                    self.errors.append(f"lever/{site} returned HTTP {response.status_code}")
                    continue
                data = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                self.errors.append(f"lever/{site} failed: {exc}")
                continue

            if not isinstance(data, list):
                self.errors.append(f"lever/{site} returned an invalid postings response")
                continue
            for row in data:
                if not isinstance(row, dict):
                    continue
                posting_id = row.get("id")
                title = str(row.get("text") or "").strip()
                url = str(row.get("hostedUrl") or "").strip()
                if not isinstance(posting_id, str) or not posting_id.strip() or not title:
                    continue
                if not re.fullmatch(re.escape(hosted_url_prefix) + r"[A-Za-z0-9-]+/?", url):
                    continue

                categories = row.get("categories")
                if not isinstance(categories, dict):
                    categories = {}
                workplace = str(row.get("workplaceType") or categories.get("commitment") or "")
                if not re.search(r"\bremote\b", workplace, re.I):
                    continue

                description_parts = []
                for key in ("descriptionPlain", "openingPlain", "additionalPlain"):
                    value = row.get(key)
                    if isinstance(value, str) and value.strip():
                        description_parts.append(value.strip())
                if not description_parts:
                    for key in ("description", "opening", "additional"):
                        value = row.get(key)
                        if isinstance(value, str) and value.strip():
                            description_parts.append(_clean_html(value))
                lists = row.get("lists")
                if isinstance(lists, dict):
                    lists = [lists]
                for section in lists if isinstance(lists, list) else []:
                    if not isinstance(section, dict):
                        continue
                    for key in ("text", "content"):
                        value = section.get(key)
                        if isinstance(value, str) and value.strip():
                            description_parts.append(_clean_html(value))
                description = "\n\n".join(part for part in description_parts if part)
                normalized = {**row, "description": description, "state": "open"}
                created_at = ""
                raw_created_at = row.get("createdAt")
                if type(raw_created_at) in (int, float) and raw_created_at > 0:
                    try:
                        created_at = datetime.fromtimestamp(raw_created_at / 1000, timezone.utc).isoformat()
                    except (OverflowError, OSError, ValueError):
                        pass
                items.append(
                    Opportunity(
                        source="lever",
                        external_id=f"{site}:{posting_id.strip()}",
                        kind="job",
                        title=title,
                        url=url,
                        repo_or_company=str(categories.get("department") or site),
                        language=str(categories.get("team") or ""),
                        hourly_usd=parse_hourly_usd(description),
                        created_at=created_at,
                        raw_json=json.dumps(normalized, ensure_ascii=False),
                    )
                )
        return items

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
