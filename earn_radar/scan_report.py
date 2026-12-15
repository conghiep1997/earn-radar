"""Local evidence history, separate from actionable opportunities and alerts."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from earn_radar.hunters.base import Opportunity


def write_scan_report(path: Path, candidates: list[Opportunity]) -> dict:
    try:
        previous = json.loads(path.read_text(encoding='utf-8'))
        old = {row['url']: row for row in previous['candidates']}
    except (OSError, ValueError, KeyError, TypeError):
        old = {}
    rows = []
    for opp in candidates:
        # These are research leads, never permission to start or alert.
        exclusions = ('No matching target stack', 'Task description missing',
                      'Issue is claimed, reserved, or lacks published task details',
                      'Issue does not accept a pull request', 'Duplicate canonical issue',
                      'Missing payout or below minimum', 'Payout amount is inconsistent',
                      'Token identity, current USD quote or liquidity unverified',
                      'Currency missing or requires token verification')
        plausible = (opp.reward_confirmed and (opp.reward_usd or opp.hourly_usd or 0) > 0
                     and opp.source_state == 'open' and opp.upfront_cost is not True
                     and opp.category not in {'closed_or_expired', 'hidden_application'}
                     and not any(reason in exclusions for reason in opp.classification_reasons))
        row = {'url': opp.url, 'title': opp.title, 'source': opp.source,
               'category': opp.category, 'reward_usd': opp.reward_usd,
               'hourly_usd': opp.hourly_usd, 'upfront_cost': opp.upfront_cost, 'reasons': opp.classification_reasons,
               'research_lead': bool(plausible), 'raw_json': opp.raw_json}
        rows.append(row)
    unchanged = sum(old.get(row['url']) == row for row in rows)
    report = {'scanned_at': datetime.now(timezone.utc).isoformat(),
              'unchanged': unchanged, 'new_or_changed': len(rows) - unchanged,
              'candidates': rows}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report
