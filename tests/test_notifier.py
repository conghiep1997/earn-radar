"""Unit tests for Telegram & Discord Notifier."""

from datetime import datetime, timezone
import json

import httpx
import pytest

from earn_radar.config import FiltersConfig

from earn_radar.hunters.base import Opportunity
from earn_radar.notifier.dispatcher import Notifier, _fit_message, _format_message


def test_silent_scan_status_retries_without_marking_opportunities(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setattr("earn_radar.notifier.dispatcher.time.sleep", lambda _: None)
    payloads = []

    def handler(request):
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return httpx.Response(429, json={"parameters": {"retry_after": 0}})
        return httpx.Response(200, json={"ok": True})

    notifier = Notifier(telegram_enabled=True, client=httpx.Client(transport=httpx.MockTransport(handler)))
    notifier.notified_ids = [42]
    assert notifier.notify_scan_status(fetched_count=0)
    assert len(payloads) == 2
    assert all(p["disable_notification"] is True for p in payloads)
    assert "Cơ hội đã quét: 0" in payloads[-1]["text"]
    assert "Task mới đủ điều kiện: 0" in payloads[-1]["text"]
    assert notifier.notified_ids == [42]


@pytest.mark.parametrize(
    "actions",
    [
        False,
        True,
    ],
)
def test_scan_status_lists_errors_and_links_to_actions_when_available(actions, monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setenv("GITHUB_ACTIONS", str(actions).lower())
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/earn-radar")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_TOKEN", "github-secret")
    payloads = []
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: payloads.append(json.loads(request.content)) or httpx.Response(200)
    ))
    assert Notifier(telegram_enabled=True, client=client).notify_scan_status(
        fetched_count=4,
        eligible_count=2,
        new_count=1,
        scan_errors=["GitHub trả HTTP 503\ngithub-secret"] + ["RemoteOK timeout"] * 8,
    )
    assert payloads[0]["disable_notification"] is True
    message = payloads[0]["text"]
    assert "Cơ hội đã quét: 4" in message
    assert "Đủ điều kiện: 2" in message
    assert "Task mới đủ điều kiện: 1" in message
    assert "9 lỗi" in message
    assert "• GitHub trả HTTP 503 ***" in message
    assert "github-secret" not in message
    assert message.count("• RemoteOK timeout") == 7
    assert "Còn 1 lỗi" in message
    assert ("https://github.com/owner/earn-radar/actions/runs/123" in message) == actions
    assert ("đầu ra lệnh scan" in message) != actions


@pytest.mark.parametrize("telegram_enabled,token,chat_id", [(False,"token","chat"), (True,"","chat"), (True,"token","")])
def test_silent_scan_status_obeys_configuration(monkeypatch, telegram_enabled, token, chat_id) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", chat_id)
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200)))
    assert not Notifier(telegram_enabled=telegram_enabled, client=client).notify_scan_status(fetched_count=0)
    assert not calls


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


def test_telegram_message_is_scannable_and_shows_matching_stack() -> None:
    opportunity = _make_high_opp("1")
    opportunity.reward_amount = opportunity.reward_usd = 25.0
    opportunity.language = "bounty, good first issue, python"
    opportunity.repo_or_company = "org/repo"

    message = _format_message(opportunity, FiltersConfig(target_stacks=['python']))

    assert message.startswith("🎯 Bounty · GitHub\nHigh bounty 1 Python")
    assert "💵 Pay: $25 USD" in message
    assert "Stack: python" in message
    assert "Stack: bounty" not in message
    assert "Repository: org/repo" in message
    assert "Task: Fix Python regression" in message
    assert "Acceptance: Regression tests pass and maintainer accepts the fix" in message
    assert "Submit: Submit a pull request" in message
    assert message.index("💵 Pay:") < message.index("Task:") < message.index("Open task:")
    assert "Score" not in message


def test_telegram_token_message_preserves_amount_price_and_quote_details() -> None:
    opportunity = _make_high_opp("1").model_copy(update={
        "payout_type": "token",
        "reward_amount": 100.0,
        "currency": "DOGE",
        "reward_usd": 5.4,
        "token_network": "Dogecoin",
        "token_price_usd": 0.054,
        "token_price_checked_at": "2026-12-14T10:00:00+00:00",
        "token_price_source": "https://api.coingecko.com/api/v3/coins/markets",
    })

    message = _format_message(opportunity)

    assert "Pay: 100 DOGE (≈ $5.40 USD)" in message
    assert "Network: Dogecoin" in message
    assert "Market quote: $0.054 USD/DOGE · CoinGecko · checked 2026-12-14T10:00:00+00:00" in message
    assert "api.coingecko.com" not in message


def test_fixed_stablecoin_message_shows_known_network() -> None:
    opportunity = _make_high_opp("1").model_copy(update={
        "reward_amount": 10.0,
        "reward_usd": 10.0,
        "currency": "USDC",
        "token_network": "Base",
    })

    assert "Network: Base" in _format_message(opportunity)


def test_long_message_keeps_complete_task_url_when_fitting_discord_limit() -> None:
    task_url = "https://jobs.example/task?id=" + ("x" * 1200)
    opportunity = _make_high_opp("1").model_copy(update={
        "title": "A very long title " * 40,
        "deliverable": "Complete this task " * 50,
        "acceptance_criteria": "Acceptance condition " * 50,
        "submission_method": "Submit a pull request " * 50,
        "url": task_url,
    })

    message = _format_message(opportunity)
    fitted = _fit_message(message, 2000)

    assert len(fitted) <= 2000
    assert fitted.endswith(f"Open task: {task_url}")


def test_message_is_skipped_when_complete_url_cannot_fit() -> None:
    text = "Alert\n\nOpen task: https://example.com/" + ("x" * 2000)

    assert _fit_message(text, 2000) is None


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
    {"reward_amount": 0, "reward_usd": 0},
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
