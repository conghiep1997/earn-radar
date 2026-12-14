"""Unit tests for Telegram & Discord Notifier."""

from datetime import datetime, timezone

import httpx
import pytest

from earn_radar.config import FiltersConfig

from earn_radar.hunters.base import Opportunity
from earn_radar.notifier.dispatcher import Notifier


def test_notifier_uses_qualification_instead_of_score(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/test")
    payloads: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(request.content.decode())
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notifier = Notifier(telegram_enabled=True, discord_enabled=True, client=client)
    actionable = _make_high_opp("1")
    actionable.reward_amount = actionable.reward_usd = 5.0
    actionable.priority_score = 0
    unsafe = _make_high_opp("2")
    unsafe.upfront_cost = None
    unsafe.priority_score = 100
    assert notifier.notify([actionable, unsafe]) == 2
    assert len(payloads) == 2
    assert all("5 USD" in payload for payload in payloads)
    assert all("Acceptance:" in payload and "Submit:" in payload for payload in payloads)
    assert all("Score" not in payload and "High bounty 2" not in payload for payload in payloads)


def _make_high_opp(ext_id: str) -> Opportunity:
    return Opportunity(
        source="github_bounty",
        external_id=ext_id,
        kind="bounty",
        title=f"High bounty {ext_id} Python",
        url=f"https://github.com/org/repo/issues/{ext_id}",
        reward_usd=200.0,
        created_at="2026-12-14T00:00:00Z",
        priority_score=90.0,
        reward_amount=200.0,
        currency="USD",
        payout_type="fixed",
        reward_confirmed=True,
        requires_application=False,
        requires_interview=False,
        upfront_cost=False,
        deliverable="Fix Python regression",
        acceptance_criteria="Regression tests pass and maintainer accepts the fix",
        submission_method="Submit a pull request",
        source_state="open",
        verified_at=datetime.now(timezone.utc).isoformat(),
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


@pytest.mark.parametrize("changes", [
    {"upfront_cost": None},
    {"upfront_cost": True},
    {"requires_application": True},
    {"requires_interview": True},
    {"reward_confirmed": False},
    {"reward_amount": 4.99, "reward_usd": 4.99},
    {"currency": "POINTS"},
    {"source_state": "closed"},
    {"verified_at": "2000-01-01T00:00:00Z"},
    {"acceptance_criteria": ""},
    {"submission_method": ""},
    {"duplicate_of": "https://github.com/org/repo/issues/1"},
])
def test_notifier_rejects_incomplete_or_ineligible_evidence(changes, monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: calls.append(request) or httpx.Response(200, json={"ok": True})
    ))
    opportunity = _make_high_opp("1").model_copy(update=changes)
    opportunity.category = "action_now"
    assert Notifier(telegram_enabled=True, client=client).notify([opportunity]) == 0
    assert calls == []


def test_notifier_honors_configured_stacks_and_rate(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: calls.append(request) or httpx.Response(200, json={"ok": True})
    ))
    opportunity = _make_high_opp("1")
    assert Notifier(telegram_enabled=True, client=client,
                    filters=FiltersConfig(target_stacks=["rust"])).notify([opportunity]) == 0
    assert Notifier(telegram_enabled=True, client=client,
                    filters=FiltersConfig(min_bounty_usd=201)).notify([opportunity]) == 0
    assert calls == []


def test_notifier_deduplicates_same_task_in_batch(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: calls.append(request) or httpx.Response(200, json={"ok": True})
    ))
    opportunity = _make_high_opp("1")
    mirror = opportunity.model_copy(update={"external_id": "mirror"})
    assert Notifier(telegram_enabled=True, client=client).notify([opportunity, mirror]) == 1
    assert len(calls) == 1
