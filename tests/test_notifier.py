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


def _make_high_opp(ext_id: str) -> Opportunity:
    return Opportunity(
        source="github_bounty",
        external_id=ext_id,
        kind="bounty",
        title=f"High bounty {ext_id}",
        url=f"https://github.com/org/repo/issues/{ext_id}",
        reward_usd=200.0,
        created_at="2026-12-14T00:00:00Z",
        priority_score=90.0,
    )


def test_notifier_rate_limits_between_multiple_telegram_messages(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    sleep_calls: list[float] = []
    monkeypatch.setattr("earn_radar.notifier.dispatcher.time.sleep", sleep_calls.append)

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notifier = Notifier(
        min_priority_score=80.0,
        telegram_enabled=True,
        discord_enabled=False,
        client=client,
    )

    sent = notifier.notify([_make_high_opp("1"), _make_high_opp("2"), _make_high_opp("3")])
    assert sent == 3
    assert len(calls) == 3
    assert sleep_calls == [0.3, 0.3]


def test_notifier_telegram_retries_once_on_429(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    sleep_calls: list[float] = []
    monkeypatch.setattr("earn_radar.notifier.dispatcher.time.sleep", sleep_calls.append)

    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 2}})
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notifier = Notifier(
        min_priority_score=80.0,
        telegram_enabled=True,
        discord_enabled=False,
        client=client,
    )

    sent = notifier.notify([_make_high_opp("1")])
    assert sent == 1
    assert attempts == 2
    assert sleep_calls == [2.0]
    assert notifier.errors == []


def test_notifier_telegram_429_stops_after_single_retry(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    sleep_calls: list[float] = []
    monkeypatch.setattr("earn_radar.notifier.dispatcher.time.sleep", sleep_calls.append)

    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, json={"ok": False})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notifier = Notifier(
        min_priority_score=80.0,
        telegram_enabled=True,
        discord_enabled=False,
        client=client,
    )

    sent = notifier.notify([_make_high_opp("1")])
    assert sent == 0
    assert attempts == 2
    assert sleep_calls == [1.0]
    assert notifier.errors == ["Telegram HTTP 429"]


def test_notifier_tracks_notified_ids_on_partial_failure(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setattr("earn_radar.notifier.dispatcher.time.sleep", lambda _: None)

    def handler(request: httpx.Request) -> httpx.Response:
        if b"High bounty 2" in request.content:
            return httpx.Response(500, json={"ok": False})
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notifier = Notifier(
        min_priority_score=80.0,
        telegram_enabled=True,
        discord_enabled=False,
        client=client,
    )

    opp1 = _make_high_opp("1")
    opp1.id = 10
    opp2 = _make_high_opp("2")
    opp2.id = 20

    sent = notifier.notify([opp1, opp2])
    assert sent == 1
    assert notifier.notified_ids == [10]
    assert notifier.errors == ["Telegram HTTP 500"]
