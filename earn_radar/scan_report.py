"""Local evidence history, separate from actionable opportunities and alerts."""
from __future__ import annotations

import json
import math
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.hunters.devpool_hunter import FEED_URL, DevPoolLead
from earn_radar.qualification import qualify


def research_leads(rows: list[dict]) -> list[dict]:
    """Show each lead once and keep the source records in the report."""
    def identity(row: dict) -> str:
        url = row['url']
        canonical = url.lower()
        return canonical.rstrip('/') if canonical.startswith('https://github.com/') else url

    seen = {identity(row) for row in rows if row['category'] == 'action_now'}
    leads = []
    for row in rows:
        if row['research_lead'] and (key := identity(row)) not in seen:
            leads.append(row)
            seen.add(key)
    return leads


def hourly_job_leads(candidates: list[Opportunity], filters: FiltersConfig) -> list[Opportunity]:
    """Return confirmed hourly job listings for review, regardless of skill area."""
    leads = []
    for opp in candidates:
        amount = opp.hourly_usd
        if (
            opp.kind == 'job'
            and opp.category in {'hidden_application', 'review_needed'}
            and opp.reward_confirmed is True
            and opp.payout_type == 'hourly'
            and opp.currency == 'USD'
            and opp.upfront_cost is not True
            and amount is not None
            and math.isfinite(amount)
            and amount > 0
            and amount >= filters.min_hourly_usd
        ):
            leads.append(opp)
    return leads


def write_scan_report(
    path: Path, candidates: list[Opportunity], *, devpool_leads: list[DevPoolLead] | None = None,
    enabled_sources: list[str] | None = None, source_errors: list[str] | None = None,
) -> dict:
    try:
        previous = json.loads(path.read_text(encoding='utf-8'))
        job_sources = {'remoteok', 'remotive', 'weworkremotely', 'hn_hiring', 'jobicy', 'lever'}
        old = {}
        for row in previous['candidates']:
            if not isinstance(row, dict) or not isinstance(row.get('source'), str) or not isinstance(row.get('url'), str):
                continue
            if 'kind' not in row:
                row = {**row, 'kind': 'job' if row.get('source') in job_sources else 'bounty'}
            old[(row['source'], row['url'])] = row
    except (OSError, ValueError, KeyError, TypeError):
        old = {}
    rows = []
    for opp in candidates:
        # These are research leads, never permission to start or alert.
        exclusions = ('No matching target stack', 'Task description missing',
                      'Issue is claimed, reserved, or lacks published task details',
                      'Issue does not accept a pull request', 'Duplicate canonical issue',
                      'Missing, non-positive, or below minimum payout', 'Missing payout or below minimum',
                      'Payout amount is inconsistent',
                      'Token identity, current USD quote or liquidity unverified',
                      'Currency missing or requires token verification')
        plausible = (opp.reward_confirmed and (opp.reward_usd or opp.hourly_usd or 0) > 0
                     and opp.source_state == 'open' and opp.upfront_cost is not True
                     and opp.category == 'review_needed'
                     and not any(reason in exclusions for reason in opp.classification_reasons))
        row = {'url': opp.url, 'title': opp.title, 'source': opp.source, 'kind': opp.kind,
               'category': opp.category, 'reward_usd': opp.reward_usd,
               'hourly_usd': opp.hourly_usd, 'upfront_cost': opp.upfront_cost, 'reasons': opp.classification_reasons,
               'requires_application': opp.requires_application, 'requires_interview': opp.requires_interview,
               'source_state': opp.source_state, 'verified_at': opp.verified_at, 'deadline': opp.deadline,
               'research_lead': bool(plausible), 'raw_json': opp.raw_json}
        rows.append(row)
    for lead in devpool_leads or []:
        rows.append({
            'url': lead.url, 'title': lead.title, 'source': 'devpool', 'kind': 'bounty', 'category': 'review_needed',
            'reward_usd': None, 'hourly_usd': None, 'upfront_cost': lead.upfront_cost,
            'reasons': lead.reasons, 'research_lead': True, 'raw_json': '{}',
            'advertised_price': lead.price_label, 'listing_url': FEED_URL,
        })
    def stable(row: dict) -> dict:
        return {key: value for key, value in row.items() if key != 'verified_at'}

    unchanged = sum(stable(old.get((row['source'], row['url']), {})) == stable(row) for row in rows)
    errors = list(source_errors or [])
    for name in ('GITHUB_TOKEN', 'TELEGRAM_BOT_TOKEN', 'DISCORD_WEBHOOK_URL'):
        if secret := os.getenv(name):
            errors = [error.replace(secret, '[redacted]') for error in errors]
    report = {'scanned_at': datetime.now(timezone.utc).isoformat(),
              'coverage': {'scope': 'Configured public sources only; not the entire web',
                           'enabled_sources': enabled_sources or [],
                           'source_errors': errors,
                           'by_source': dict(Counter(row['source'] for row in rows)),
                           'by_category': dict(Counter(row['category'] for row in rows)),
                           'blockers': dict(Counter(reason for row in rows if row['category'] != 'action_now'
                                                    for reason in set(row['reasons'])))},
              'unchanged': unchanged, 'new_or_changed': len(rows) - unchanged,
              'candidates': rows}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report
