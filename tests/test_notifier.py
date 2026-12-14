"""Unit tests for Telegram & Discord Notifier."""

import httpx

from earn_radar.hunters.base import Opportunity
from earn_radar.notifier.dispatcher import Notifier


def test_notifier_sends_only_above_threshold(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/test")

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notifier = Notifier(
        min_priority_score=80.0,
        telegram_enabled=True,
        discord_enabled=True,
        client=client,
    )

    high = Opportunity(
        source="github_bounty",
        external_id="h1",
        kind="bounty",
        title="High score bounty",
        url="https://github.com/org/repo/issues/1",
        reward_usd=200.0,
        created_at="2026-12-14T00:00:00Z",
        priority_score=90.0,
    )
    low = Opportunity(
        source="remoteok",
        external_id="l1",
        kind="job",
        title="Low score job",
        url="https://remoteok.com/1",
        hourly_usd=10.0,
        created_at="2026-12-14T00:00:00Z",
        priority_score=50.0,
    )

    sent = notifier.notify([high, low])
    assert sent == 2
    assert len(calls) == 2
