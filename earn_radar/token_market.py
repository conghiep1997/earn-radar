"""Independent token identity, USD price, and tradability evidence.

Daily traded volume is a conservative liquidity proxy, not a guaranteed fill.
Only the verifier's CoinGecko response establishes the quote, never listing text.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math

import httpx

from earn_radar.hunters.base import Opportunity

API = "https://api.coingecko.com/api/v3"
SUPPORTED_ASSETS = {
    "BTC": "bitcoin", "ETH": "ethereum", "BNB": "binancecoin", "XRP": "ripple",
    "SOL": "solana", "TRX": "tron", "DOGE": "dogecoin", "ADA": "cardano",
    "LINK": "chainlink", "LTC": "litecoin",
    "USDT": "tether", "USDC": "usd-coin", "DAI": "dai", "PYUSD": "paypal-usd",
    "USDS": "usds", "FDUSD": "first-digital-usd",
}
PRICE_MAX_AGE = timedelta(minutes=15)
MIN_DAILY_VOLUME_USD = 100_000
VOLUME_TO_REWARD_RATIO = 1000


def _positive_number(value: object) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("Boolean market value")
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0:
        raise ValueError("Missing or invalid market value")
    return number


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Missing market timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Market timestamp has no timezone")
    return parsed


def verify_token_reward(
    opp: Opportunity, client: httpx.Client | None = None, *, now: datetime | None = None,
) -> Opportunity:
    """Return a fresh copy with quote evidence, or cleared evidence on failure.

    Only the fixed popular-coin and stablecoin allowlist is supported.
    Contract variants and unknown symbols remain unverified.
    """
    result = opp.model_copy(deep=True)
    if opp.payout_type != "token":
        return result
    result.reward_usd = None
    result.token_asset_id = ""
    result.token_price_usd = None
    result.token_volume_24h_usd = None
    result.token_price_checked_at = None
    result.token_price_source = ""
    result.token_liquidity_verified = False
    if not opp.reward_confirmed:
        return result

    connection = client
    own_client = client is None
    try:
        amount = _positive_number(opp.reward_amount)
        currency = opp.currency.upper()
        network = opp.token_network.strip()
        contract = opp.token_contract.strip()
        asset_id = SUPPORTED_ASSETS.get(currency)
        if not asset_id or contract or network not in {"", asset_id}:
            return result
        url = f"{API}/coins/markets"
        params = {"vs_currency": "usd", "ids": asset_id}
        connection = client or httpx.Client(timeout=15.0, follow_redirects=False)
        response = connection.get(url, params=params)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list) or len(data) != 1:
            return result
        data = data[0]
        if not isinstance(data, dict) or data.get("id") != asset_id:
            return result
        price, volume = data.get("current_price"), data.get("total_volume")
        if not isinstance(asset_id, str) or not asset_id:
            return result
        if str(data.get("symbol", "")).upper() != currency:
            return result
        price, volume = _positive_number(price), _positive_number(volume)
        checked = _timestamp(data.get("last_updated"))
        current = now or datetime.now(timezone.utc)
        if checked > current + timedelta(minutes=5) or current - checked > PRICE_MAX_AGE:
            return result
        usd = amount * price
        if volume < max(Decimal(MIN_DAILY_VOLUME_USD), usd * VOLUME_TO_REWARD_RATIO):
            return result
        if not all(math.isfinite(float(number)) for number in (usd, price, volume)):
            return result
        result.reward_usd = float(usd)
        result.token_asset_id = asset_id
        result.token_price_usd = float(price)
        result.token_volume_24h_usd = float(volume)
        result.token_price_checked_at = checked.isoformat()
        result.token_price_source = url
        result.token_liquidity_verified = True
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, InvalidOperation, OverflowError):
        # API errors, malformed payloads, and unsupported assets fail closed.
        return result
    finally:
        if own_client and connection is not None:
            connection.close()
    return result
