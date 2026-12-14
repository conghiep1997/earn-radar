"""Telegram & Discord webhook notifier for high-priority opportunities."""

from __future__ import annotations

import logging
import os

import httpx

from earn_radar.hunters.base import Opportunity

logger = logging.getLogger(__name__)


def _format_message(opp: Opportunity) -> str:
    rate = (
        f"${opp.reward_usd:.0f} bounty"
        if opp.reward_usd is not None
        else (f"${opp.hourly_usd:.0f}/hr" if opp.hourly_usd is not None else "Rate N/A")
    )
    return (
        f"🔥 [earn-radar] Score {opp.priority_score:.0f}/100 | {opp.kind.upper()} ({opp.source})\n"
        f"{opp.title}\n"
        f"Rate: {rate} | Stack/Repo: {opp.repo_or_company or opp.language or '-'}\n"
        f"{opp.url}"
    )


class Notifier:
    """Dispatches alerts to Telegram and/or Discord for opportunities >= threshold."""

    def __init__(
        self,
        min_priority_score: float = 80.0,
        telegram_enabled: bool = False,
        discord_enabled: bool = False,
        client: httpx.Client | None = None,
    ) -> None:
        self.min_priority_score = min_priority_score
        self.telegram_enabled = telegram_enabled
        self.discord_enabled = discord_enabled
        self._external_client = client
        self.errors: list[str] = []

    def notify(self, opportunities: list[Opportunity]) -> int:
        """Send alerts for qualifying opportunities. Returns count of alerts sent."""
        qualifying = [o for o in opportunities if o.priority_score >= self.min_priority_score]
        if not qualifying or (not self.telegram_enabled and not self.discord_enabled):
            return 0

        self.errors.clear()
        sent = 0
        client = self._external_client or httpx.Client(timeout=10.0, follow_redirects=False)
        try:
            tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
            tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
            discord_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

            for opp in qualifying:
                text = _format_message(opp)
                if self.telegram_enabled and tg_token and tg_chat:
                    try:
                        resp = client.post(
                            f"https://api.telegram.org/bot{tg_token}/sendMessage",
                            json={"chat_id": tg_chat, "text": text},
                        )
                        if resp.status_code == 200:
                            sent += 1
                        else:
                            self.errors.append(f"Telegram HTTP {resp.status_code}")
                    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                        safe_err = str(exc).replace(tg_token, "***")
                        self.errors.append(f"Telegram error: {safe_err}")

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
                        else:
                            self.errors.append(f"Discord HTTP {resp.status_code}")
                    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                        safe_err = str(exc).replace(discord_url, "***")
                        self.errors.append(f"Discord error: {safe_err}")
        finally:
            if self._external_client is None:
                client.close()
        return sent
