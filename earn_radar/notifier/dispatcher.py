"""Telegram & Discord webhook notifier for verified, actionable opportunities."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Sequence
from decimal import Decimal

import httpx

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.qualification import qualify

logger = logging.getLogger(__name__)


def _message_field(value: str, limit: int = 200) -> str:
    """Keep source-provided text on one readable, bounded line."""
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) > limit:
        shortened = compact[: limit - 1].rstrip()
        if " " in shortened:
            shortened = shortened.rsplit(" ", 1)[0]
        return shortened + "…"
    return compact


def _actions_run_url() -> str | None:
    if os.getenv("GITHUB_ACTIONS") != "true":
        return None
    server = os.getenv("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    repository = os.getenv("GITHUB_REPOSITORY", "")
    run_id = os.getenv("GITHUB_RUN_ID", "")
    if (
        re.fullmatch(r"https?://[a-zA-Z0-9.-]+(?::[0-9]+)?", server)
        and re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repository)
        and re.fullmatch(r"[0-9]+", run_id)
    ):
        url = f"{server}/{repository}/actions/runs/{run_id}"
        if len(url) <= 512:
            return url
    return None


def _format_scan_status(
    fetched_count: int, eligible_count: int, new_count: int, scan_errors: Sequence[str]
) -> str:
    status = "⚠️ Scan có lỗi" if scan_errors else "✅ Scan hoàn tất"
    lines = [
        "📡 earn-radar · Báo cáo scan",
        status,
        "",
        f"Cơ hội đã quét: {fetched_count}",
        f"Đủ điều kiện: {eligible_count}",
        f"Task mới đủ điều kiện: {new_count}",
    ]
    if not scan_errors:
        return "\n".join(lines)

    lines.extend(("", f"⚠️ Chi tiết · {len(scan_errors)} lỗi"))
    secrets = [
        value for name in ("GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN", "DISCORD_WEBHOOK_URL")
        if (value := os.getenv(name, "").strip())
    ]
    detail_limit = 8
    for error in scan_errors[:detail_limit]:
        for secret in secrets:
            error = error.replace(secret, "***")
        lines.append(f"• {_message_field(error)}")
    run_url = _actions_run_url()
    if len(scan_errors) > detail_limit:
        remaining = f"… Còn {len(scan_errors) - detail_limit} lỗi."
        lines.append(remaining if run_url else f"{remaining} Xem đầu ra lệnh scan.")
    if run_url:
        lines.extend(("", f"🔗 Log GitHub Actions: {run_url}"))
    return "\n".join(lines)


def _format_number(value: float) -> str:
    rendered = format(Decimal(str(value)), "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _format_pay(opp: Opportunity) -> str:
    if opp.payout_type == "token":
        amount = f"{_format_number(opp.reward_amount)} {opp.currency}" if opp.reward_amount is not None else opp.currency
        if opp.reward_usd is not None:
            amount += f" (≈ ${opp.reward_usd:,.2f} USD)"
        return f"Pay: {amount}"

    if opp.payout_type == "hourly":
        amount = opp.hourly_usd if opp.hourly_usd is not None else opp.reward_amount
        currency = opp.currency or "USD"
        if amount is None:
            return "Pay: rate unavailable"
        value = f"${_format_number(amount)} USD" if currency == "USD" else f"{_format_number(amount)} {currency}"
        return f"Pay: {value}/hour"

    amount = opp.reward_amount if opp.reward_amount is not None else opp.reward_usd
    if amount is None:
        return "Pay: rate unavailable"
    currency = opp.currency or ("USD" if opp.reward_usd is not None else "")
    value = f"${_format_number(amount)} USD" if currency == "USD" else f"{_format_number(amount)} {currency}".strip()
    return f"Pay: {value}"


def _format_message(opp: Opportunity, filters: FiltersConfig | None = None) -> str:
    kind = "Bounty" if opp.kind == "bounty" else "Job"
    source = {
        "github_bounty": "GitHub",
        "remote_job": "Remote job board",
        "remoteok": "RemoteOK",
        "remotive": "Remotive",
        "weworkremotely": "We Work Remotely",
        "hn_hiring": "Hacker News Hiring",
        "lever": "Lever job board",
    }.get(opp.source, opp.source.replace("_", " ").title())
    filters = filters or FiltersConfig()
    haystack = f"{opp.title} {opp.language} {opp.repo_or_company}".lower()
    matching_stacks = [stack for stack in filters.target_stacks if stack.strip().lower() in haystack]
    sections = [
        "\n".join((
            f"🎯 {kind} · {source}",
            _message_field(opp.title, 160),
        )),
        "\n".join((
            "💰 REWARD",
            f"💵 {_format_pay(opp)}",
        )),
    ]

    match_lines = []
    if matching_stacks:
        match_lines.append(f"Stack: {_message_field(', '.join(matching_stacks), 100)}")
    elif opp.language:
        label = "Labels" if opp.source == "github_bounty" else "Tags"
        match_lines.append(f"{label}: {_message_field(opp.language, 100)}")
    if opp.repo_or_company:
        project_label = "Repository" if opp.kind == "bounty" else "Company"
        match_lines.append(f"{project_label}: {_message_field(opp.repo_or_company, 100)}")
    if match_lines:
        sections.append("\n".join(("🧩 MATCH", *match_lines)))

    task_lines = []
    if opp.deliverable:
        task_lines.append(f"Task: {_message_field(opp.deliverable)}")
    if opp.acceptance_criteria:
        task_lines.append(f"Acceptance: {_message_field(opp.acceptance_criteria)}")
    if opp.submission_method:
        task_lines.append(f"Submit: {_message_field(opp.submission_method, 180)}")
    if opp.deadline:
        task_lines.append(f"Deadline: {_message_field(opp.deadline, 80)}")
    if task_lines:
        sections.append("\n".join(("📋 TASK DETAILS", *task_lines)))

    token_lines = []
    if opp.token_network:
        token_lines.append(f"Network: {_message_field(opp.token_network, 60)}")
    if opp.payout_type == "token":
        if opp.token_price_checked_at:
            checked = _message_field(opp.token_price_checked_at, 40)
            provider = "CoinGecko" if "api.coingecko.com" in opp.token_price_source else "market source"
            if opp.token_price_usd is not None:
                price = (
                    f"${opp.token_price_usd:,.2f} USD/{opp.currency}"
                    if opp.token_price_usd >= 1
                    else f"${_format_number(opp.token_price_usd)} USD/{opp.currency}"
                )
                token_lines.append(f"Market quote: {price} · {provider} · checked {checked}")
            else:
                token_lines.append(f"Market quote: {provider} · checked {checked}")
    if token_lines:
        sections.append("\n".join(("🪙 TOKEN DETAILS", *token_lines)))

    task_url = re.sub(r"\s+", "", opp.url)
    links = [f"Open task: {task_url}"]
    try:
        gitpay = json.loads(opp.raw_json).get('gitpay')
    except (AttributeError, TypeError, ValueError):
        gitpay = None
    if isinstance(gitpay, dict) and type(gitpay.get('id')) is int:
        links.append(f"Gitpay bounty: https://gitpay.me/#/task/{gitpay['id']}")
    sections.append("\n".join(links))
    return "\n\n━━━━━━━━━━━━━━━━━━\n\n".join(sections)


def _fit_message(text: str, limit: int) -> str | None:
    """Fit platform limits by shortening details while keeping the task URL whole."""
    if len(text) <= limit:
        return text
    marker = "Open task: "
    marker_index = text.rfind(marker)
    if marker_index < 0:
        return None
    details = text[:marker_index].rstrip()
    suffix = "\n\n" + text[marker_index:]
    if len(suffix) >= limit:
        return None
    prefix_limit = limit - len(suffix) - 1
    return f"{details[:prefix_limit].rstrip()}…{suffix}"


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
        *,
        silent: bool = False,
    ) -> bool:
        """Send a single Telegram message, retrying once on HTTP 429."""
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {"chat_id": chat_id, "text": text}
        if silent:
            payload["disable_notification"] = True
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

    def notify_scan_status(
        self,
        *,
        fetched_count: int,
        eligible_count: int = 0,
        new_count: int = 0,
        scan_errors: Sequence[str] = (),
    ) -> bool:
        """Send a silent scan report with counts and available error details."""
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if not self.telegram_enabled or not token or not chat_id:
            return False
        text = _format_scan_status(fetched_count, eligible_count, new_count, scan_errors)
        client = self._external_client or httpx.Client(timeout=10.0, follow_redirects=False)
        try:
            return self._send_telegram(client, token, chat_id, text, silent=True)
        finally:
            if self._external_client is None:
                client.close()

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
                text = _format_message(opp, self.filters)
                opp_sent = False
                if self.telegram_enabled and tg_token and tg_chat:
                    if tg_attempted and self.telegram_delay > 0:
                        time.sleep(self.telegram_delay)
                    tg_attempted = True
                    telegram_text = _fit_message(text, 4000)
                    if telegram_text is None:
                        self.errors.append("Telegram message skipped: task URL exceeds its message limit")
                    elif self._send_telegram(client, tg_token, tg_chat, telegram_text):
                        sent += 1
                        opp_sent = True

                if self.discord_enabled and discord_url:
                    discord_text = _fit_message(text, 2000)
                    if discord_text is None:
                        self.errors.append("Discord message skipped: task URL exceeds its 2000-character limit")
                    else:
                        try:
                            resp = client.post(
                                discord_url,
                                json={
                                    "content": discord_text,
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
