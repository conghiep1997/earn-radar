"""Evidence-based qualification. Missing evidence never grants eligibility."""
from __future__ import annotations

import json
import re
import math
from datetime import datetime, timedelta, timezone

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity

_MONEY = re.compile(r"(?:(?P<prefix>\$|USD)\s*(?P<a>\d+(?:,\d{3})*(?:\.\d+)?)(?P<scale>[kKmM])?|(?P<b>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<suffix>USDC|USDT|USD|sats?|points?|[A-Z][A-Z0-9]{1,9})\b|(?P<c>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<dollar>\$))", re.I)
_CONTEXT = re.compile(r"\b(?:reward|bounty|fixed[ -]price|payment|payout|pay|rate)\b", re.I)
_UNCERTAIN = re.compile(r"\b(?:prize[ -]pool|hackathon|first place|contest|competition|leaderboard|lottery|up to|winners?|top \d+|not guaranteed|no payment (?:is )?guaranteed|may receive|at our discretion|not (?:a |an )?(?:reward|bounty)|no guaranteed)\b", re.I)
_NO_UPFRONT_RE = re.compile(
    r'\b(?:no upfront (?:costs?|fees?|payments?)|no (?:costs?|fees?|deposit|entry fee)|free to (?:participate|submit)|'
    r'(?:(?:will\s+)?never|will not|won\'t)\s+ask\s+(?:you\s+)?(?:to\s+pay|for)\s+(?:any\s+)?'
    r'(?:upfront\s+)?(?:costs?|fees?|payments?|deposits?))\b',
    re.I,
)


def parse_reward(text: str) -> tuple[float | None, str, str, bool]:
    """Parse a labelled payout, preserving non-USD units and uncertain prizes.

    Explicit reward lines take precedence over a bracketed bounty title, which
    prevents a mirror's headline conversion replacing the actual source amount.
    Multiple conflicting amounts remain unconfirmed.
    """
    lines = text.splitlines()
    labelled = [line for line in lines if re.match(r'\s*(?:[-*]\s*)?(?:\*\*)?(?:reward|bounty|fixed[ -]price|payment|payout|pay|rate|hourly rate)(?:\*\*)?\s*(?::|(?=\$|USD|\d))', line, re.I) and _MONEY.search(line)]
    candidates = labelled or [line for line in lines[:1] if re.match(r"\s*\[\s*(?:\$|USD\b)", line, re.I)]
    if any(re.search(r'(?<!\d)\.\d|\d[eE][+-]?\d', line) for line in candidates):
        return None, '', 'unknown', False
    if any(re.search(r'\b0,\d|\b[A-Za-z][A-Za-z0-9]*\.[A-Za-z0-9]+', line) for line in candidates):
        return None, '', 'unknown', False
    if any(re.search(r'(?<!\w)-\s*\d', line) for line in candidates):
        return None, '', 'unknown', False
    parsed: list[tuple[float, str]] = []
    for line in candidates:
        for match in _MONEY.finditer(line):
            value = float((match.group('a') or match.group('b') or match.group('c')).replace(',', ''))
            scale = (match.group('scale') or '').lower()
            if scale:
                value *= 1000 if scale == 'k' else 1000000
            unit = (match.group('prefix') or match.group('suffix') or match.group('dollar')).upper()
            if unit == '$':
                unit = 'USD'
            if value > 0:
                parsed.append((value, unit))
    if not parsed:
        return None, '', 'unknown', False
    amount, currency = parsed[0]
    paid_in = re.findall(r'paid in ([A-Za-z0-9]+)', text, re.I)
    paid_in += [unit for line in candidates for unit in re.findall(r'\bin ([A-Za-z0-9]+)\b', line, re.I)]
    paid_in += [unit for line in candidates for unit in re.findall(r'(?:\$|USD)\s*\d[\d,.]*[kKmM]?\s+([A-Z]{2,10})\b', line)]
    if any(re.search(r'winning|/(?:year|yr)|per (?:year|annum)', line, re.I) for line in candidates):
        return amount, currency, 'unknown', False
    uncertain = any(unit.upper() not in {'USD', 'USDC', 'USDT'} for unit in paid_in) or bool(_UNCERTAIN.search(text)) or bool(re.search(r'only the best|in (?:ETH|BTC|tokens)', text, re.I)) or any(
        re.search(r'\b(?:no (?:reward|bounty)|(?:points?|sats?|CAD|AUD|EUR|GBP)|in tokens?)\b|\d\s*[-\u2013\u2014]\s*\d', line, re.I)
        for line in candidates
    ) or any(re.search(r'/month|/week|/day|per (?:month|week|day)|\d+\s*(?:to|[-\u2013\u2014])\s*\$?\d+', line, re.I) for line in candidates)
    payout = 'contest' if uncertain else ('fixed' if currency in {'USD', 'USDC', 'USDT'} else 'token')
    if payout == 'token' and any(re.search(r'/\s*h\b|/\s*h(?:ou)?r|per hour|hourly', line, re.I) for line in candidates):
        return amount, currency, 'unknown', False
    if payout == 'fixed' and any(re.search(r'(?:/\s*h(?:ou)?r|per hour)', line, re.I) for line in candidates):
        payout = 'hourly'
    return amount, currency, payout, not uncertain and len(set(parsed)) == 1 and currency not in {'POINTS', 'POINT', 'SATS', 'SAT'} and payout in {'fixed', 'hourly', 'token'}


def _field(text: str, names: str) -> str:
    match = re.search(rf"^[ \t]*(?:[-*][ \t]*)?(?:\*\*)?(?:{names})(?:\*\*)?[ \t]*:[ \t]*(.+)$", text, re.I | re.M)
    return match.group(1).strip().strip('*').strip() if match else ''


def extract_evidence(opp: Opportunity) -> Opportunity:
    """Extract explicit source terms; absence of a fee mention is unknown."""
    result = opp.model_copy(deep=True)
    try:
        payload = json.loads(opp.raw_json)
    except (ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    body = str(payload.get('body') or payload.get('description') or payload.get('text') or payload.get('comment_text') or '')
    if opp.kind == 'job':
        from bs4 import BeautifulSoup

        # Use the same HTML normalization as the feed hunters, including entities
        # and inline tags that split the low end of a pay range.
        body = BeautifulSoup(body, 'html.parser').get_text(' ', strip=True)
    text = f'{opp.title}\n{body}'
    amount, currency, payout, confirmed = parse_reward(text)
    result.reward_amount, result.currency = amount, currency
    result.payout_type, result.reward_confirmed = payout, confirmed
    result.reward_usd = amount if confirmed and payout == 'fixed' and currency in {'USD', 'USDC', 'USDT'} else None
    result.hourly_usd = amount if confirmed and payout == 'hourly' else None
    if result.kind == 'job':
        # Job feeds often publish pay in a separate structured field. Re-read
        # that source evidence here so normalization does not erase the rate
        # already found by the hunter, and prefer the low end of a stated range.
        from earn_radar.hunters.remote_job_hunter import parse_hourly_usd, unsafe_hourly_terms

        salary_fields = [
            str(payload.get(key) or '').strip()
            for key in ('salary', 'salary_range', 'hourly_rate', 'compensation')
            if payload.get(key)
        ]
        hourly_text = ' '.join(salary_fields) if salary_fields else body
        hourly_amount = parse_hourly_usd(hourly_text)
        pay_context = f'{text}\n{hourly_text}'
        unsafe_pay = bool(_UNCERTAIN.search(pay_context) or unsafe_hourly_terms(pay_context))
        if not salary_fields and not re.search(r'\b(?:pay|paying|rate|salary|compensation|earn|hiring)\b', body, re.I):
            hourly_amount = None
        if unsafe_pay:
            hourly_amount = None
        if hourly_amount is not None:
            result.reward_amount = hourly_amount
            result.currency = 'USD'
            result.payout_type = 'hourly'
            result.reward_confirmed = True
            result.reward_usd = None
            result.hourly_usd = hourly_amount
        else:
            # An annual or otherwise non-hourly structured salary is stronger
            # evidence than a stray hourly-looking example in the description.
            result.reward_amount = None
            result.currency = ''
            result.payout_type = 'unknown'
            result.reward_confirmed = False
            result.reward_usd = None
            result.hourly_usd = None
    result.token_network = _field(body, r'token network|asset platform|network')
    result.token_contract = _field(body, r'token contract|contract address|contract')
    networks = re.findall(r'^\s*(?:[-*]\s*)?(?:\*\*)?(?:token network|asset platform|network)(?:\*\*)?\s*:\s*(.+)$', body, re.I | re.M)
    if len({n.strip().lower() for n in networks}) > 1 or re.search(r'\btestnet\b|\bsepolia\b|\bdevnet\b', text, re.I):
        result.reward_confirmed = False
    if result.token_contract and result.payout_type == 'fixed':
        result.payout_type = 'token'
        result.reward_usd = None
    if result.currency in {'USDC', 'USDT'} and result.token_network.lower() not in {'', 'ethereum', 'base', 'solana', 'tron', 'polygon', 'arbitrum-one', 'optimistic-ethereum', 'binance-smart-chain'}:
        result.reward_confirmed = False
    # Source text is never a trusted market quote. Reverify after extraction.
    result.token_asset_id = ''
    result.token_price_usd = None
    result.token_volume_24h_usd = None
    result.token_price_checked_at = None
    result.token_price_source = ''
    result.token_liquidity_verified = False
    result.deliverable = _field(body, r'deliverable|task|scope')
    result.acceptance_criteria = _field(body, r'acceptance criteria|acceptance|definition of done')
    result.submission_method = _field(body, r'submission|submit|how to submit')
    result.deadline = _field(body, r'deadline|submissions close') or None
    # Negative assertions must be explicit; positive requirements take precedence.
    result.requires_application = False if re.search(r'\b(?:no (?:application|CV|resume)(?: required)?(?![ \t]+fee)|no hiring process|start directly)\b', text, re.I) else None
    result.requires_interview = False if re.search(r'\bno (?:live |spoken )?interviews?\b', text, re.I) else None
    positive_text = re.sub(r'\bno (?:application|CV|resume|(?:live |spoken )?interviews?)(?: required)?\b', '', text, flags=re.I)
    if re.search(r'\b(?:must apply|apply (?:first|now|here|with|for|before)|send (?:your |a )?(?:CV|resume)|(?:CV|resume|application) required)\b', positive_text, re.I):
        result.requires_application = True
    if re.search(r'\binterviews?\b', positive_text, re.I):
        result.requires_interview = True
    no_fee = _NO_UPFRONT_RE.search(text)
    result.upfront_cost = False if no_fee else None
    fee_text = _NO_UPFRONT_RE.sub('', text)
    fee_evidence = re.search(
        r'\b(?:deposit|entry fees?|registration fees?|paid API key|participation (?:costs?|fees?)|costs? \$|'
        r'(?:must )?(?:purchase|buy) (?:API )?credits|must (?:deposit|purchase|buy|pay)|'
        r'requires? (?:a )?(?:deposit|payment|paid API|credits)|'
        r'(?:may|might|could|can|will|must)\s+(?:also\s+)?require\s+(?:a )?(?:payment|fee|deposit|paid access|subscription|credits)|'
        r'on-chain (?:fee|cost))\b',
        fee_text,
        re.I,
    )
    if fee_evidence:
        result.upfront_cost = True
    fee_names = r'(?:API|transaction|network) fees?'
    if re.search(rf'\b{fee_names}\b', fee_text, re.I) and result.upfront_cost is not True:
        # Bounty participants can incur these costs to submit or collect pay.
        # Keep ambiguous mentions blocked rather than letting fee boilerplate win.
        result.upfront_cost = True if result.kind == 'bounty' else None
    if re.search(
        rf'\b(?:you|applicants?|participants?|workers?|contributors?|builders?)\b[^.\n]{{0,80}}'
        rf'\b(?:pay|cover|fund|responsible for|bear)\b[^.\n]{{0,40}}\b{fee_names}\b|'
        rf'\b{fee_names}\b[^.\n]{{0,60}}\b(?:paid|covered|funded|borne) by (?:you|the (?:worker|participant|applicant))\b',
        fee_text, re.I,
    ):
        result.upfront_cost = True
    if re.search(r'\bgas (?:is )?required|\bpay (?:for )?gas|\bmust fund\b', fee_text, re.I):
        result.upfront_cost = True
    if re.search(r'\bgas fees?\b|\bstake\s+\d|\bsend\b.{0,40}\bfirst\b', fee_text, re.I):
        result.upfront_cost = True
    if re.search(r'\bstaking (?:is )?required\b|\bsend\s+\$?\d', fee_text, re.I):
        result.upfront_cost = True
    if re.search(r'\b(?:upfront|application|registration|entry) (?:fees?|costs?|payments?)\b|\bpay\b.{0,35}\bfee\b', fee_text, re.I):
        result.upfront_cost = True
    payload_url = str(payload.get('html_url') or '').rstrip('/').lower()
    state = str(payload.get('state') or '').lower()
    result.source_state = state if state in {'open', 'closed'} else 'unknown'
    if result.verified_at is None and result.source_state == 'open' and not payload_url:
        result.verified_at = datetime.now(timezone.utc).isoformat()
    if payload_url and payload_url != opp.url.rstrip('/').lower():
        result.source_state = 'unknown'
    return result


def _date(raw: str | None) -> datetime | None:
    try:
        value = datetime.fromisoformat(raw.replace('Z', '+00:00')) if raw else None
        return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value
    except (ValueError, TypeError):
        return None


def qualify(opp: Opportunity, filters: FiltersConfig, *, now: datetime | None = None) -> Opportunity:
    result = opp.model_copy(deep=True)
    reasons: list[str] = []
    current = now or datetime.now(timezone.utc)
    expiry = _date(opp.deadline)
    if opp.source_state == 'closed' or (expiry and expiry <= current):
        result.category = 'closed_or_expired'
        result.classification_reasons = ['Source closed or deadline expired']
        return result
    if (opp.kind == 'job' and (opp.requires_application is not False or opp.requires_interview is not False)) or opp.requires_application is True or opp.requires_interview is True:
        result.category = 'hidden_application'
        result.classification_reasons = ['Recruitment/application/interview workflow']
        if opp.upfront_cost is True:
            result.classification_reasons.append('Upfront cost or paid access mentioned')
        elif opp.upfront_cost is None:
            result.classification_reasons.append('Upfront cost unknown')
        return result
    if opp.duplicate_of:
        reasons.append('Duplicate canonical issue')
    token = opp.payout_type == 'token'
    if not opp.reward_confirmed or opp.payout_type not in {'fixed', 'hourly', 'token'}:
        reasons.append('Payout is not confirmed compensation')
    if token:
        from earn_radar.token_market import SUPPORTED_ASSETS, API
        asset_id = SUPPORTED_ASSETS.get(opp.currency)
        identity_valid = bool(asset_id and opp.token_asset_id == asset_id and not opp.token_contract
            and opp.token_network in {'', asset_id}
            and opp.token_price_source == f'{API}/coins/markets')
        quote_time = _date(opp.token_price_checked_at)
        price = opp.token_price_usd
        volume = opp.token_volume_24h_usd
        amount = opp.reward_amount
        valid_numbers = all(v is not None and math.isfinite(v) and v > 0 for v in (price, volume, amount))
        calculated = amount * price if valid_numbers else None
        if (not identity_valid or not opp.token_liquidity_verified or not opp.token_asset_id
                or not opp.token_price_source.startswith('https://api.coingecko.com/api/v3/')
                or quote_time is None or current - quote_time > timedelta(minutes=15)
                or quote_time > current + timedelta(minutes=5) or not valid_numbers
                or volume < max(100000, calculated * 1000)
                or opp.reward_usd is None or not math.isclose(opp.reward_usd, calculated, rel_tol=1e-9)):
            reasons.append('Token identity, current USD quote or liquidity unverified')
    elif opp.currency not in {'USD', 'USDC', 'USDT'}:
        reasons.append('Currency requires token verification')
    value = opp.hourly_usd if opp.payout_type == 'hourly' else opp.reward_usd
    threshold = filters.min_hourly_usd if opp.payout_type == 'hourly' else filters.min_bounty_usd
    if value is None or value < threshold:
        reasons.append('Missing payout or below minimum')
    if opp.reward_amount is None or (not token and value is not None and opp.reward_amount != value):
        reasons.append('Payout amount is inconsistent')
    haystack = f'{opp.title} {opp.language} {opp.repo_or_company}'.lower()
    if not any(stack.strip().lower() in haystack for stack in filters.target_stacks if stack.strip()):
        reasons.append('No matching target stack')
    for value, label in [(opp.requires_application, 'Application requirement'), (opp.requires_interview, 'Interview requirement'), (opp.upfront_cost, 'Upfront cost')]:
        if value is not False:
            reasons.append(f'{label} present or unknown')
    for value, label in [(opp.deliverable, 'Deliverable'), (opp.acceptance_criteria, 'Acceptance criteria'), (opp.submission_method, 'Submission method')]:
        if not value.strip():
            reasons.append(f'{label} missing')
    if opp.source_state != 'open':
        reasons.append('Open state unverified')
    verified = _date(opp.verified_at)
    if verified is None or verified > current + timedelta(minutes=5) or current - verified > timedelta(hours=24):
        reasons.append('Source verification missing or stale')
    if opp.deadline and expiry is None:
        reasons.append('Deadline invalid')
    if not re.fullmatch(r'https://github\.com/[^/]+/[^/]+/issues/\d+/?', opp.url) and expiry is None:
        reasons.append('Listing deadline unverified')
    result.category = 'review_needed' if reasons else 'action_now'
    result.classification_reasons = reasons or ['Confirmed direct task with no upfront cost']
    return result
