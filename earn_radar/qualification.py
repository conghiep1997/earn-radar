"""Evidence-based qualification. Missing evidence never grants eligibility."""
from __future__ import annotations

import json
import re
import math
from datetime import datetime, timedelta, timezone

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity

_MONEY = re.compile(r"(?:(?P<prefix>\$|\bUSD)\s*(?P<a>\d+(?:,\d{3})*(?:\.\d+)?)(?P<scale>[kKmM])?|(?<![\w.])(?P<b>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<suffix>USDC|USDT|USD|sats?|points?|[A-Z][A-Z0-9]{1,9})\b|(?<![\w.])(?P<c>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<dollar>\$))", re.I)
_CONTEXT = re.compile(r"\b(?:reward|bounty|fixed[ -]price|payment|payout|pay|rate)\b", re.I)
_UNCERTAIN = re.compile(r"\b(?:prize[ -]pool|hackathon|first place|contest|competition|leaderboard|lottery|up to|winners?|top \d+|not guaranteed|no payment (?:is )?guaranteed|may receive|at our discretion|not (?:a |an )?(?:reward|bounty)|no guaranteed)\b", re.I)
_NO_UPFRONT_RE = re.compile(
    r'\b(?:no upfront (?:costs?|fees?|payments?)|no (?:costs?|fees?|deposit|entry fee)|free to (?:participate|submit)|'
    r'(?:(?:will\s+)?never|will not|won\'t)\s+ask\s+(?:you\s+)?(?:to\s+pay|for)\s+(?:any\s+)?'
    r'(?:upfront\s+)?(?:costs?|fees?|payments?|deposits?))\b',
    re.I,
)
_NO_INTERVIEW_RE = re.compile(
    r'\b(?:no (?:(?:formal|live|spoken|phone|video|job) )?interviews?(?: required)?|'
    r'without (?:an? )?(?:(?:formal|live|spoken|phone|video|job) )?interviews?|'
    r'interview[ -]free|no hiring process)\b', re.I,
)
_IMMEDIATE_ACCESS_RE = re.compile(
    r'\b(?:start|begin|access|accept|pick up)\s+(?:paid\s+|available\s+)?'
    r'(?:tasks?|work(?:ing)?|jobs?|assignments?)\b'
    r'[^.!?\n]{0,50}\b(?:now|today|immediately|instantly|right away|directly)\b', re.I,
)
_WAIT_FOR_SELECTION_RE = re.compile(
    r'\b(?:wait(?:ing)? for (?:approval|acceptance|selection)|pending approval|'
    r'(?:subject to|requires?|after) (?:manual |account |application )?approval|'
    r'if (?:you are |you.re )?(?:selected|accepted|approved)|'
    r'only (?:selected|approved|accepted) (?:applicants|workers)|'
    r'(?:pass|complete|take) (?:an? |the )?(?:assessment|screening|qualification test)|'
    r'waitlist|waiting list|approval (?:is )?required|must be approved|'
    r'(?:assessment|screening|qualification test) (?:is |will be )?required|'
    r'(?:subject to|after) (?:a |an |the )?(?:assessment|screening|qualification test)|'
    r'after (?:being )?(?:selected|approved|accepted|passing (?:a |an |the )?(?:test|assessment|screening))|'
    r'(?:cannot|can.t|not|unable to|never|do not|don.t)[^.!?\n]{0,60}'
    r'(?:start|begin|access|accept|pick up)\s+(?:paid\s+)?(?:tasks?|work(?:ing)?|jobs?|assignments?))\b', re.I,
)


def parse_reward(text: str) -> tuple[float | None, str, str, bool]:
    """Parse a labelled payout, preserving non-USD units and uncertain prizes.

    Explicit reward lines take precedence over a bracketed bounty title, which
    prevents a mirror's headline conversion replacing the actual source amount.
    Multiple conflicting amounts remain unconfirmed.
    """
    lines = text.splitlines()
    # Only exact payout headings establish payment context. Keep the entire
    # section together so ranges, competing amounts and qualifications survive.
    for name, section in _heading_sections(text):
        if re.fullmatch(r'reward|bounty|fixed[ -]price|payment|payout|pay|rate|hourly rate', name, re.I):
            lines.append(f'{name}: {section}')
    labelled = [line for line in lines if re.match(r'\s*(?:[-*]\s*)?(?:\*\*)?(?:reward|bounty|fixed[ -]price|payment|payout|pay|rate|hourly rate)(?:\*\*)?\s*(?::|(?=\$|USD|\d))', line, re.I) and _MONEY.search(line)]
    title_reward = re.match(r"\s*\[\s*bounty\s*:\s*((?:\$|USD\b)[^]\n]+)\]", lines[0], re.I) if lines else None
    if title_reward and not labelled:
        labelled = [f'Bounty: {title_reward.group(1)}']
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
            if not math.isfinite(value):
                return None, '', 'unknown', False
            unit = (match.group('prefix') or match.group('suffix') or match.group('dollar')).upper()
            if unit == '$':
                unit = 'USD'
            if value > 0:
                parsed.append((value, unit))
    if not parsed:
        return None, '', 'unknown', False
    amount, currency = parsed[0]
    paid_in = re.findall(r'paid in ([A-Z][A-Z0-9]{1,9})\b', text, re.I)
    paid_in += [unit for line in candidates for unit in re.findall(r'(?:\$|USD)\s*\d[\d,.]*[kKmM]?\s+([A-Z]{2,10})\b', line)]
    paid_in += [unit for line in candidates for unit in re.findall(
        r'(?:\$|USD)\s*\d[\d,.]*[kKmM]?\s+in\s+(?!a\b|an\b|the\b|this\b|that\b|our\b|your\b)([A-Z][A-Z0-9]{1,9})\b',
        line, re.I,
    )]
    paid_in += [unit for line in candidates for unit in re.findall(
        r'(?:\$|USD)\s*\d[\d,.]*[kKmM]?\s*[([{]?\s*(USDC|USDT)\b', line, re.I,
    )]
    for line in lines:
        normalized = line.replace('**', '').replace('__', '')
        normalized = re.sub(r'^\s*[-*]\s*', '', normalized).strip()
        field = re.match(r'(?:payment(?: currency)?|payout(?: currency)?|currency|token)\s*:\s*(.+)$', normalized, re.I)
        if field:
            value = field.group(1).strip()
            settlement_unit = re.match(r'(?:\$\s*\d[\d,.]*\s*)?([A-Za-z][A-Za-z0-9]{1,9})\b', value)
            if settlement_unit:
                paid_in.append(settlement_unit.group(1))
    paid_in = [unit.upper() for unit in paid_in]
    if currency == 'USD' and paid_in and paid_in[0] in {'USDC', 'USDT'}:
        currency = paid_in[0]
    if any(re.search(r'winning|/(?:year|yr)|per (?:year|annum)', line, re.I) for line in candidates):
        return amount, currency, 'unknown', False
    uncertain = len(set(paid_in)) > 1 or any(unit not in {'USD', 'USDC', 'USDT'} for unit in paid_in) or bool(_UNCERTAIN.search(text)) or bool(re.search(r'only the best|in (?:ETH|BTC|tokens)', text, re.I)) or any(
        re.search(r'\b(?:no (?:reward|bounty)|(?:points?|sats?|CAD|AUD|EUR|GBP)|in tokens?)\b|\d\s*[-\u2013\u2014]\s*\d', line, re.I)
        for line in candidates
    ) or any(re.search(r'/month|/week|/day|per (?:month|week|day)|\d+\s*(?:to|[-\u2013\u2014])\s*\$?\d+', line, re.I) for line in candidates)
    payout = 'contest' if uncertain else ('fixed' if currency == 'USD' else 'token')
    if payout == 'token' and any(re.search(r'/\s*h\b|/\s*h(?:ou)?r|per hour|hourly', line, re.I) for line in candidates):
        return amount, currency, 'unknown', False
    if payout == 'fixed' and any(re.search(r'(?:/\s*h(?:ou)?r|per hour)', line, re.I) for line in candidates):
        payout = 'hourly'
    return amount, currency, payout, not uncertain and len(set(parsed)) == 1 and currency not in {'POINTS', 'POINT', 'SATS', 'SAT'} and payout in {'fixed', 'hourly', 'token'}


def _heading_sections(text: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    heading = ''
    content: list[str] = []
    fenced = False
    for line in text.splitlines():
        if re.match(r'^\s*(?:```|~~~)', line):
            fenced = not fenced
            continue
        if fenced:
            continue
        match = re.match(r'^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$', line)
        if match:
            if heading:
                sections.append((heading, ' '.join(content).strip()))
            heading = match.group(1).strip().strip('*').strip().rstrip(':').strip()
            content = []
        elif heading and line.strip():
            content.append(line.strip())
    if heading:
        sections.append((heading, ' '.join(content).strip()))
    return sections


def _field(text: str, names: str) -> str:
    match = re.search(rf"^[ \t]*(?:[-*][ \t]*)?(?:\*\*)?(?:{names})(?:\*\*)?[ \t]*:[ \t]*(.+)$", text, re.I | re.M)
    if match:
        return match.group(1).strip().strip('*').strip()
    for name, section in _heading_sections(text):
        if re.fullmatch(names, name, re.I):
            return section
    return ''


def extract_evidence(opp: Opportunity) -> Opportunity:
    """Extract explicit source terms; absence of a fee mention is unknown."""
    result = opp.model_copy(deep=True)
    try:
        payload = json.loads(opp.raw_json)
    except (ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    issuehunt = payload.get('issuehunt')
    if not isinstance(issuehunt, dict) or issuehunt.get('funded') is not True:
        issuehunt = None
    if issuehunt is not None:
        try:
            pool_amount = float(issuehunt.get('pool_usd'))
        except (TypeError, ValueError):
            pool_amount = 0.0
        if math.isfinite(pool_amount) and pool_amount > 0:
            result.funding_pool_usd = pool_amount
    body = str(payload.get('body') or payload.get('description') or payload.get('text') or payload.get('comment_text') or '')
    if opp.kind == 'job':
        from bs4 import BeautifulSoup

        if opp.source == 'jobicy':
            body = str(payload.get('jobDescription') or body)
        # Use the same HTML normalization as the feed hunters, including entities
        # and inline tags that split the low end of a pay range.
        body = BeautifulSoup(body, 'html.parser').get_text(' ', strip=True)
    text = f'{opp.title}\n{body}'
    amount, currency, payout, confirmed = parse_reward(text)
    result.reward_amount, result.currency = amount, currency
    result.payout_type, result.reward_confirmed = payout, confirmed
    result.reward_usd = amount if confirmed and payout == 'fixed' and currency == 'USD' else None
    result.hourly_usd = amount if confirmed and payout == 'hourly' else None
    if result.kind == 'job':
        # Job feeds often publish pay in a separate structured field. Re-read
        # that source evidence here so normalization does not erase the rate
        # already found by the hunter, and prefer the low end of a stated range.
        from earn_radar.hunters.remote_job_hunter import parse_hourly_usd, parse_jobicy_hourly_usd, unsafe_hourly_terms

        salary_fields = [
            str(payload.get(key) or '').strip()
            for key in ('salary', 'salary_range', 'hourly_rate', 'compensation')
            if payload.get(key)
        ]
        hourly_text = ' '.join(salary_fields) if salary_fields else body
        structured_jobicy_pay = result.source == 'jobicy' and any(
            payload.get(key) is not None for key in ('salaryMin', 'salaryMax', 'salaryPeriod', 'salaryCurrency')
        )
        if structured_jobicy_pay:
            hourly_amount = parse_jobicy_hourly_usd(payload, body)
        else:
            hourly_amount = parse_hourly_usd(hourly_text, explicit_currency=result.source == 'jobicy')
        pay_context = f'{text}\n{hourly_text}'
        unsafe_pay = bool(_UNCERTAIN.search(pay_context) or unsafe_hourly_terms(pay_context))
        if not structured_jobicy_pay and not salary_fields and not re.search(r'\b(?:pay|paying|rate|salary|compensation|earn|hiring)\b', body, re.I):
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
    explicit_stack = _field(body, r'tech stack|technologies|languages?|stack')
    if explicit_stack:
        explicit_stack = re.split(r';|\.(?=\s|$)', explicit_stack, maxsplit=1)[0]
        result.language = ', '.join(dict.fromkeys(
            value.strip().casefold() for value in explicit_stack.split(',') if value.strip()
        ))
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
    result.deadline = (
        str(payload.get('deadline')) if opp.source == 'superteam_earn' and payload.get('deadline')
        else _field(body, r'deadline|submissions close') or None
    )
    if result.kind == 'job' and result.source == 'jobicy' and isinstance(expiry := payload.get('expiryDate'), str):
        result.deadline = expiry or result.deadline
    # Negative assertions must be explicit; positive requirements take precedence.
    self_service = bool(_IMMEDIATE_ACCESS_RE.search(text))
    result.requires_application = False if self_service or re.search(r'\b(?:no (?:application|CV|resume)(?: required)?(?![ \t]+fee)|no hiring process|start directly)\b', text, re.I) else None
    result.requires_interview = False if _NO_INTERVIEW_RE.search(text) else None
    positive_text = _NO_INTERVIEW_RE.sub('', text)
    positive_text = re.sub(r'\bno (?:application|CV|resume)(?: required)?\b', '', positive_text, flags=re.I)
    if re.search(r'\b(?:must apply|apply (?:first|now|here|with|for|before|to|and)|send (?:your |a )?(?:CV|resume)|(?:CV|resume|application) required)\b', positive_text, re.I):
        result.requires_application = True
    if result.kind == 'job' and result.source == 'jobicy':
        result.requires_application = True
    if re.search(r'\binterviews?\b', positive_text, re.I):
        result.requires_interview = True
    if _WAIT_FOR_SELECTION_RE.search(text):
        result.requires_application = True
    no_fee = _NO_UPFRONT_RE.search(text)
    result.upfront_cost = False if no_fee else None
    fee_text = _NO_UPFRONT_RE.sub('', text)
    fee_text = re.sub(r'\bno (?:training|equipment) fees?\b', '', fee_text, flags=re.I)
    fee_evidence = re.search(
        r'\b(?:deposit|entry fees?|registration fees?|paid API key|participation (?:costs?|fees?)|mandatory charge|costs? \$|'
        r'(?:must )?(?:purchase|buy) (?:API )?credits|(?:purchase|buy) (?:a )?(?:paid )?(?:API )?(?:subscription|access|service)|'
        r'(?:requires?|must)\s+(?:you\s+to\s+)?(?:purchase|purchasing|buy|buying)\s+(?:a\s+)?(?:paid\s+)?(?:API\s+)?(?:subscription|access|service)|'
        r'(?:requires?|must)\s+(?:a\s+)?(?:real\s+)?paid\s+(?:API|gateway|service|account|subscription|access)\b|'
        r'(?:a\s+)?paid\s+(?:account|API key|subscription|service|gateway|access)\s+(?:is\s+)?required|must (?:deposit|purchase|buy|pay)|'
        r'(?:need|have)\s+to\s+pay\s+(?:\$\s*)?\d[^.\n]{0,50}\b(?:before|to start|for testing|to submit)|'
        r'(?:pay|cover|paying|covering)\s+(?:a\s+)?(?:mandatory\s+)?(?:\$\s*)?\d[^.\n]{0,50}\b(?:before|to start|unlock|for testing|to submit)|'
        r'(?:contributors?|participants?|workers?|applicants?)\s+(?:must\s+)?(?:pay|cover)\b[^.\n]{0,70}\b(?:charge|cost|fee|\$|USD)\b|'
        r'paid\s+[\w -]{0,35}(?:account|subscription|service|API key)\s+(?:is\s+)?(?:required|mandatory)|'
        r'(?:must|need to|have to)\s+(?:use|subscribe to)\s+(?:a\s+)?paid\b|'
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
    if re.search(r'\b(?:upfront|application|registration|entry|activation|verification|onboarding) (?:fees?|costs?|payments?)\b|\b(?:training|equipment) fees?\b|\bpay\b.{0,35}\bfee\b', fee_text, re.I):
        result.upfront_cost = True
    payload_url = str(payload.get('html_url') or '').rstrip('/').lower()
    state = str(payload.get('state') or '').lower()
    result.source_state = state if state in {'open', 'closed'} else 'unknown'
    if isinstance(gitpay := payload.get('gitpay'), dict):
        amount = gitpay.get('reward_usd')
        if type(amount) not in (int, float) or not math.isfinite(amount) or amount <= 0:
            amount = None
        result.reward_usd = result.reward_amount = amount
        result.hourly_usd = None
        result.currency = 'USD'
        result.payout_type = 'fixed'
        result.reward_confirmed = amount is not None
        pr_count = gitpay.get('open_pr_count')
        result.competition_count = pr_count if type(pr_count) is int and pr_count >= 0 else 0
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


def qualify(
    opp: Opportunity, filters: FiltersConfig, *, now: datetime | None = None, gitpay_allowed: bool = True,
) -> Opportunity:
    result = opp.model_copy(deep=True)
    reasons: list[str] = []
    current = now or datetime.now(timezone.utc)
    expiry = _date(opp.deadline)
    try:
        payload = json.loads(opp.raw_json)
    except (ValueError, TypeError):
        payload = {}
    labels = payload.get('labels', []) if isinstance(payload, dict) else []
    if not isinstance(labels, list):
        labels = []
    labels = [str(label.get('name', '') if isinstance(label, dict) else label).strip().casefold() for label in labels]
    if 'paid' in labels:
        result.category = 'closed_or_expired'
        result.classification_reasons = ['Source marks this bounty paid']
        return result
    if opp.source_state == 'closed' or (expiry and expiry <= current):
        result.category = 'closed_or_expired'
        result.classification_reasons = ['Source closed or deadline expired']
        return result
    body = str(payload.get('body') or payload.get('description') or payload.get('text') or '') if isinstance(payload, dict) else ''
    if opp.kind == 'job':
        from bs4 import BeautifulSoup
        body = BeautifulSoup(str(payload.get('jobDescription') or body), 'html.parser').get_text(' ', strip=True) if isinstance(payload, dict) else body
    immediate_access = opp.kind != 'job' or bool(_IMMEDIATE_ACCESS_RE.search(body))
    if not immediate_access or (opp.kind == 'job' and (opp.requires_application is not False or opp.requires_interview is not False)) or opp.requires_application is True or opp.requires_interview is True:
        result.category = 'hidden_application'
        result.classification_reasons = ['Recruitment/application/interview workflow']
        if not immediate_access:
            result.classification_reasons.append('Immediate task access unverified')
        if opp.upfront_cost is True:
            result.classification_reasons.append('Upfront cost or paid access mentioned')
        elif opp.upfront_cost is None:
            result.classification_reasons.append('Upfront cost unknown')
        if opp.source == 'jobicy':
            result.classification_reasons.append('Jobicy listing: verify location eligibility and permission to use AI')
        return result
    if opp.duplicate_of:
        reasons.append('Duplicate canonical issue')
    gitpay = payload.get('gitpay') if isinstance(payload, dict) else None
    independent_gitpay_payout = isinstance(gitpay, dict) and opp.reward_confirmed and opp.reward_usd is not None
    if isinstance(gitpay, dict):
        if not gitpay_allowed:
            reasons.append('Gitpay is disabled or payout setup is unverified in the current configuration')
        raw_checked = gitpay.get('verified_at')
        checked = _date(raw_checked) if isinstance(raw_checked, str) else None
        if checked is None or checked > current or current - checked > timedelta(hours=24):
            reasons.append('Gitpay funding verification missing or stale')
        if gitpay.get('payout_ready') is not True:
            reasons.append('Gitpay payout setup unverified')
        pr_count = gitpay.get('open_pr_count')
        if type(pr_count) is not int or pr_count < 0:
            reasons.append('Open related pull request count unverified')
        elif pr_count > 2:
            reasons.append('More than two open pull requests reference this issue')
        deadline = gitpay.get('deadline')
        if deadline is not None:
            expiry_gitpay = _date(deadline) if isinstance(deadline, str) else None
            if expiry_gitpay is None or expiry_gitpay <= current:
                reasons.append('Gitpay deadline invalid or expired')
    if not independent_gitpay_payout and opp.funding_pool_usd is not None and opp.funding_pool_usd > 0:
        try:
            issuehunt_meta = json.loads(opp.raw_json).get('issuehunt', {})
        except (ValueError, TypeError, AttributeError):
            issuehunt_meta = {}
        if not isinstance(issuehunt_meta, dict) or issuehunt_meta.get('share_confirmed') is not True:
            reasons.append('IssueHunt funding pool does not confirm an individual payout share')
    try:
        superteam_meta = json.loads(opp.raw_json).get('superteam_earn', {})
    except (ValueError, TypeError, AttributeError):
        superteam_meta = {}
    if not independent_gitpay_payout and isinstance(superteam_meta, dict) and superteam_meta.get('competitive') is True:
        reasons.append('Superteam Earn bounty is competitive; no individual payout is guaranteed')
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
    elif opp.payout_type in {'fixed', 'hourly'} and opp.currency != 'USD':
        reasons.append('Currency missing or requires token verification')
    value = opp.hourly_usd if opp.payout_type == 'hourly' else opp.reward_usd
    threshold = filters.min_hourly_usd if opp.payout_type == 'hourly' else filters.min_bounty_usd
    if value is None or not math.isfinite(value) or value <= 0 or value < threshold:
        reasons.append('Missing, non-positive, or below minimum payout')
    if value is not None and (opp.reward_amount is None or (not token and opp.reward_amount != value)):
        reasons.append('Payout amount is inconsistent')
    body = str(payload.get('body') or payload.get('description') or '') if isinstance(payload, dict) else ''
    github_issue = bool(re.fullmatch(r'https://github\.com/[^/]+/[^/]+/issues/\d+/?', opp.url))
    body_scope = re.sub(
        r'^\s*(?:[-*]\s*)?(?:\*\*)?(?:reward|bounty|payment|payout|no upfront costs?|no fees?|no deposit|free to submit)(?:\*\*)?\s*:?.*$',
        '', body, flags=re.I | re.M,
    )
    substantive_scope = len(re.sub(r'\W', '', body_scope)) >= 30
    has_actionable_work = bool(re.search(
        r'\b(?:add|build|change|create|debug|design|document|edit|fix|implement|improve|investigate|migrate|port|remove|repair|resolve|support|test|transcribe|translate|update|write)\b',
        f'{opp.title} {body_scope}', re.I,
    ))
    haystack = f'{opp.title} {opp.language} {opp.repo_or_company} {body}'.lower()
    explicit_stack = _field(body, r'tech stack|technologies|languages?|stack')
    if explicit_stack:
        # An explicit task stack takes priority over incidental mentions of the
        # source implementation (e.g. porting Python code to Rust).
        haystack = re.split(r';|\.(?=\s|$)', explicit_stack, maxsplit=1)[0].lower()
    positive_stack = not filters.target_stacks
    for stack in filters.target_stacks:
        stack = stack.strip().lower()
        if not stack:
            continue
        term = re.escape(stack)
        occurrences = list(re.finditer(rf'(?<![a-z0-9]){term}(?![a-z0-9])', haystack, re.I))
        if not occurrences:
            continue
        # Explicit instructions against a stack invalidate that stack match,
        # even when it also appears in a title or repository label.
        negated = bool(re.search(
            rf'\b(?:do not|don.t|must not|should not|avoid|without|no)\s+(?:use\s+)?(?:\w+\s+){{0,2}}{term}\b',
            body, re.I,
        ) or re.search(rf'\b{term}\s+(?:is\s+)?(?:not allowed|prohibited|forbidden)\b', body, re.I)
            or re.search(rf'\b{term}\s+(?:must|should)\s+not\s+be\s+used\b', body, re.I)
            or re.search(rf'\b{term}\s+(?:is\s+)?not\s+(?:permitted|allowed|supported)\b', body, re.I))
        if not negated:
            positive_stack = True
            break
    if not positive_stack:
        reasons.append('No matching target stack')
    checks = [(result.upfront_cost, 'Upfront cost')]
    if opp.kind == 'job':
        checks = [
            (opp.requires_application, 'Application requirement'),
            (opp.requires_interview, 'Interview requirement'),
            *checks,
        ]
    for value, label in checks:
        if value is not False:
            reasons.append(f'{label} present or unknown')
    if github_issue:
        # The issue body is the scope; the conventional contribution path is a PR.
        if (not (substantive_scope and has_actionable_work)
                and not (opp.deliverable.strip() and opp.acceptance_criteria.strip() and opp.submission_method.strip())):
            reasons.append('Task description missing')
        assignees = payload.get('assignees', []) if isinstance(payload, dict) else []
        if ('claimed' in labels or 'assigned' in labels or 'in progress' in labels
                or bool(assignees)
                or re.search(r'\b(?:already claimed|already assigned|work has started|in progress by|placeholder only|details? (?:will|to) be announced|reserved for (?:our )?(?:internal|core) team|internal team only|core team only)\b', body, re.I)):
            reasons.append('Issue is claimed, reserved, or lacks published task details')
        if (re.search(r'\b(?:do not|don.t|no)\s+(?:submit|open|send)\s+(?:a\s+)?(?:PR|pull requests?|patch(?:es)?)\b', body, re.I)
                or re.search(r'\bno\s+(?:external|outside|community)\s+(?:PRs?|pull requests?)\s+(?:(?:are|will be)\s+)?(?:accepted|allowed|considered|reviewed)\b', body, re.I)):
            reasons.append('Issue does not accept a pull request')
    if not github_issue or isinstance(gitpay, dict):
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
