"""Telegram & Discord webhook notifier for verified, actionable opportunities."""

from __future__ import annotations

import logging
import os
import time

import httpx

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.qualification import qualify

logger = logging.getLogger(__name__)


def _format_message(opp: Opportunity) -> str:
    amount = opp.reward_amount if opp.reward_amount is not None else (
        opp.reward_usd if opp.reward_usd is not None else opp.hourly_usd
    )
    rate = f"{amount:g} {opp.currency}" if amount is not None else "Rate N/A"
    if opp.payout_type == "hourly":
        rate += "/hr"
    if opp.payout_type == 'token':
        rate += f' (~${opp.reward_usd:.2f} USD at verification time)'
        rate += f'\nPrice checked: {opp.token_price_checked_at} | Source: {opp.token_price_source}'
    return (
        f"[earn-radar] {opp.kind.upper()} ({opp.source})\n"
        f"{opp.title}\n"
        f"Reward: {rate} | Stack/Repo: {opp.repo_or_company or opp.language or '-'}\n"
        f"Acceptance: {opp.acceptance_criteria}\n"
        f"Submit: {opp.submission_method}\n"
        f"{opp.url}"
    )


def _parse_retry_after(resp: httpx.Response, default: float = 1.0) -> float:
    """Extract a bounded retry delay in seconds from a Telegram 429 response."""
    header_val = resp.headers.get("Retry-After")
    if header_val is not None:
        try:
            return max(0.0, min(float(header_val), 10.0))
        except ValueError:
            pass
    try:
        data = resp.json()
        if isinstance(data, dict):
            params = data.get("parameters")
            if isinstance(params, dict) and params.get("retry_after") is not None:
                return max(0.0, min(float(params["retry_after"]), 10.0))
    except ValueError:
        pass
    return default


class Notifier:
    """Dispatches alerts only for opportunities that pass current qualification rules."""

    def __init__(
        self,
        telegram_enabled: bool = False,
        discord_enabled: bool = False,
        client: httpx.Client | None = None,
        telegram_delay: float = 0.3,
        filters: FiltersConfig | None = None,
    ) -> None:
        self.filters = filters or FiltersConfig()
        self.telegram_enabled = telegram_enabled
        self.discord_enabled = discord_enabled
        self._external_client = client
        self.telegram_delay = max(0.0, telegram_delay)
        self.errors: list[str] = []
        self.notified_ids: list[int] = []

    def _send_telegram(
        self,
        client: httpx.Client,
        token: str,
        chat_id: str,
        text: str,
    ) -> bool:
        """Send a single Telegram message, retrying once on HTTP 429."""
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {"chat_id": chat_id, "text": text}
        try:
            resp = client.post(url, json=payload)
            if resp.status_code == 429:
                delay = _parse_retry_after(resp)
                logger.warning("Telegram HTTP 429; retrying once after %.2fs", delay)
                time.sleep(delay)
                resp = client.post(url, json=payload)
            if resp.status_code == 200:
                return True
            self.errors.append(f"Telegram HTTP {resp.status_code}")
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            safe_err = str(exc).replace(token, "***")
            self.errors.append(f"Telegram error: {safe_err}")
        return False

    def notify(self, opportunities: list[Opportunity]) -> int:
        """Send alerts for qualifying opportunities. Returns count of alerts sent."""
        self.errors.clear()
        self.notified_ids.clear()
        qualifying = []
        seen_urls: set[str] = set()
        for opportunity in opportunities:
            checked = qualify(opportunity, self.filters)
            if checked.category != "action_now" or checked.url in seen_urls:
                continue
            qualifying.append(checked)
            seen_urls.add(checked.url)
        if not qualifying or (not self.telegram_enabled and not self.discord_enabled):
            return 0

        sent = 0
        tg_attempted = False
        client = self._external_client or httpx.Client(timeout=10.0, follow_redirects=False)
        try:
            tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
            tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
            discord_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

            for opp in qualifying:
                text = _format_message(opp)
                opp_sent = False
                if self.telegram_enabled and tg_token and tg_chat:
                    if tg_attempted and self.telegram_delay > 0:
                        time.sleep(self.telegram_delay)
                    tg_attempted = True
                    if self._send_telegram(client, tg_token, tg_chat, text):
                        sent += 1
                        opp_sent = True

                if self.discord_enabled and discord_url:
                    try:
                        resp = client.post(
                            discord_url,
                            json={
                                "content": text[:2000],
                                "allowed_mentions": {"parse": []},
                            },
                        )
                        if resp.status_code in (200, 204):
                            sent += 1
                            opp_sent = True
                        else:
                            self.errors.append(f"Discord HTTP {resp.status_code}")
                    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                        safe_err = str(exc).replace(discord_url, "***")
                        self.errors.append(f"Discord error: {safe_err}")

                if opp_sent and opp.id is not None:
                    self.notified_ids.append(opp.id)
        finally:
            if self._external_client is None:
                client.close()
        return sent
