from datetime import datetime, timedelta, timezone

import httpx
import pytest

from earn_radar.hunters.base import Opportunity
from earn_radar.token_market import verify_token_reward
from earn_radar.token_market import SUPPORTED_ASSETS

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def token(currency="ETH", amount=.002, **fields):
    return Opportunity(source="github", external_id="1", kind="bounty", title="Python task",
                       url="https://github.com/a/b/issues/1", created_at=NOW.isoformat(),
                       currency=currency, reward_amount=amount, reward_confirmed=True,
                       payout_type="token", **fields)


def market(**fields):
    return {"id": "ethereum", "symbol": "eth", "current_price": 3000,
            "total_volume": 10_000_000, "last_updated": NOW.isoformat(), **fields}


def verify(opp, payload, status=200):
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(status, json=payload))) as client:
        return verify_token_reward(opp, client, now=NOW)


@pytest.mark.parametrize("currency,asset,price,amount", [
    ("ETH", "ethereum", 3000, .002), ("BTC", "bitcoin", 100000, .00005),
    ("SOL", "solana", 100, .05),
])
def test_native_identity_and_conversion(currency, asset, price, amount):
    original = token(currency, amount)
    result = verify(original, [market(id=asset, symbol=currency.lower(), current_price=price)])
    assert result.reward_usd == pytest.approx(amount * price)
    assert result.token_asset_id == asset
    assert result.token_liquidity_verified
    assert result.token_price_source == "https://api.coingecko.com/api/v3/coins/markets"
    assert original.reward_usd is None

@pytest.mark.parametrize('currency,asset', list(SUPPORTED_ASSETS.items()))
def test_allowlist_uses_fixed_asset_id(currency, asset):
    result = verify(token(currency, 10), [market(id=asset, symbol=currency.lower(), current_price=1)])
    assert result.reward_usd == 10
    assert result.token_asset_id == asset


@pytest.mark.parametrize("change", [
    {"total_volume": 99999}, {"current_price": None}, {"current_price": "NaN"},
    {"current_price": True}, {"total_volume": float("inf")},
    {"last_updated": (NOW - timedelta(minutes=16)).isoformat()},
    {"last_updated": (NOW + timedelta(minutes=6)).isoformat()},
    {"last_updated": "2026-12-14T12:00:00"}, {"id": "fake-ethereum"}, {"symbol": "fake"},
])
def test_invalid_market_evidence_clears_cached_evidence(change):
    original = token(reward_usd=500, token_price_usd=999, token_liquidity_verified=True)
    result = verify(original, [market(**change)])
    assert result.reward_usd is None
    assert not result.token_liquidity_verified
    assert result.token_price_usd is None


def test_volume_must_be_large_relative_to_reward():
    assert verify(token(amount=100), [market(total_volume=1_000_000)]).reward_usd is None


def test_arbitrary_tokens_not_supported_even_with_contract():
    assert verify(token("ABC", 10, token_network="ethereum", token_contract="0xabc"), {}).reward_usd is None


def test_solana_contract_case_is_not_normalized():
    opp = token("ABC", 10, token_network="solana", token_contract="AbC")
    payload = {"id": "abc", "symbol": "abc", "platforms": {"solana": "abc"}}
    assert verify(opp, payload).reward_usd is None


@pytest.mark.parametrize("payload,status", [([], 200), ({}, 200), ({"error": "rate limit"}, 429)])
def test_api_failure_is_not_listing_valuation(payload, status):
    assert verify(token(), payload, status).reward_usd is None


def test_symbol_only_unknown_token_never_fetches_or_uses_supplied_asset_id():
    opp = token("ABC", 10, token_asset_id="bitcoin", reward_usd=100000)
    def fail(request):
        raise AssertionError("Unknown token must require contract identity")
    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        result = verify_token_reward(opp, client, now=NOW)
    assert result.reward_usd is None
    assert result.token_asset_id == ""


def test_transport_timeout_clears_prior_quote():
    def timeout(request):
        raise httpx.ReadTimeout("market timeout", request=request)
    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        result = verify_token_reward(token(reward_usd=6, token_liquidity_verified=True), client, now=NOW)
    assert result.reward_usd is None
    assert result.token_price_checked_at is None
