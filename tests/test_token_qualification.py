from datetime import datetime, timezone, timedelta
import json
import pytest
from earn_radar.hunters.base import Opportunity
from earn_radar.config import FiltersConfig
from earn_radar.qualification import extract_evidence, qualify


def token():
    now = datetime.now(timezone.utc).isoformat()
    opp = extract_evidence(Opportunity(source='github', external_id='1', kind='bounty',
        title='Python fix', url='https://github.com/a/b/issues/1', created_at=now, verified_at=now,
        raw_json=json.dumps({'state':'open','body':'Reward: 0.01 ETH\nDeliverable: Fix Python\nAcceptance: Tests pass\nSubmission: PR\nNo application. No interview. No upfront costs.'})))
    return opp.model_copy(update=dict(reward_usd=20, token_asset_id='ethereum', token_price_usd=2000,
        token_volume_24h_usd=1000000, token_price_checked_at=now,
        token_price_source='https://api.coingecko.com/api/v3/coins/markets', token_liquidity_verified=True))


def test_token_qualifies_and_roundtrips(tmp_path):
    from earn_radar.db import Database
    from earn_radar.notifier.dispatcher import _format_message
    opp = qualify(token(), FiltersConfig())
    assert opp.category == 'action_now'
    assert '0.01 ETH' in _format_message(opp)
    assert '$20.00' in _format_message(opp)
    db = Database(tmp_path/'tokens.db'); db.migrate(); db.upsert_opportunities([opp])
    restored = db.list_opportunities()[0]
    assert restored.token_price_usd == 2000
    assert qualify(restored, FiltersConfig()).category == 'action_now'


@pytest.mark.parametrize('changes', [dict(token_price_usd=None), dict(token_liquidity_verified=False),
    dict(reward_usd=4.99), dict(upfront_cost=True), dict(token_volume_24h_usd=99999),
    dict(token_price_checked_at=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()),
    dict(token_asset_id=''), dict(token_price_source='https://listing.example/quote'),
    dict(token_price_usd=float('nan')), dict(source_state='unknown')])
def test_token_missing_or_unsafe_evidence_stays_review(changes):
    assert qualify(token().model_copy(update=changes), FiltersConfig()).category == 'review_needed'


def test_extraction_does_not_trust_cached_quote():
    fresh = extract_evidence(token())
    assert fresh.reward_usd is None
    assert fresh.token_price_usd is None
    assert not fresh.token_liquidity_verified


@pytest.mark.parametrize('currency', ['USDC', 'USDT'])
def test_stablecoin_bounties_require_market_verification(currency):
    source = Opportunity(source='github', external_id='stable', kind='bounty',
        title='Python fix', url='https://github.com/a/b/issues/1', created_at='2026-12-14',
        raw_json=json.dumps({'body': f'Reward: 10 {currency}'}))
    extracted = extract_evidence(source)
    assert extracted.payout_type == 'token'
    assert extracted.reward_usd is None
    assert qualify(extracted, FiltersConfig()).category == 'review_needed'


@pytest.mark.parametrize('body', ['Reward: $10 paid in doge', 'Reward: $10\nPaid in DOGE'])
def test_paid_in_token_is_case_insensitive_and_requires_token_verification(body):
    source = Opportunity(source='github', external_id='doge', kind='bounty',
        title='Python fix', url='https://github.com/a/b/issues/1', created_at='2026-12-14',
        raw_json=json.dumps({'body': body}))
    extracted = extract_evidence(source)
    assert not extracted.reward_confirmed
    assert qualify(extracted, FiltersConfig()).category == 'review_needed'

@pytest.mark.parametrize('reward', ['10 USDC.e', '1 ETH.e', '0,001 ETH'])
def test_ambiguous_variants_not_confirmed(reward):
    from earn_radar.qualification import parse_reward
    assert parse_reward('Reward: ' + reward)[3] is False
