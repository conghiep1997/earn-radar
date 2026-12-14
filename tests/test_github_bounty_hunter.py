"""Unit tests for GitHubBountyHunter with mocked HTTP transport."""

import httpx

from earn_radar.hunters.github_bounty_hunter import GitHubBountyHunter, parse_reward_usd


def test_parse_reward_usd() -> None:
    assert parse_reward_usd("[$150] Fix memory leak") == 150.0
    assert parse_reward_usd("Reward: USD 250") == 250.0
    assert parse_reward_usd("Bounty 1,200$") == 1200.0
    assert parse_reward_usd("$0 then $200") == 200.0
    assert parse_reward_usd("No reward mentioned") is None


def test_github_bounty_hunter_fetch_mocked() -> None:
    payload = {
        "items": [
            {
                "id": 9001,
                "title": "[$200] Add async retry",
                "html_url": "https://github.com/acme/cli/issues/42",
                "repository_url": "https://api.github.com/repos/acme/cli",
                "body": "Bounty via https://algora.io/acme/cli/42",
                "labels": [{"name": "bounty"}, {"name": "python"}],
                "comments": 3,
                "created_at": "2026-12-14T01:00:00Z",
            }
        ]
    }

    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    hunter = GitHubBountyHunter(labels=["bounty"], per_page=5, token="test-tok", client=client)
    items = hunter.fetch()

    assert seen_auth == ["Bearer test-tok"]
    assert len(items) == 1
    opp = items[0]
    assert opp.source == "github_bounty"
    assert opp.external_id == "9001"
    assert opp.repo_or_company == "acme/cli"
    assert opp.reward_usd == 200.0
    assert opp.competition_count == 3


def test_github_bounty_hunter_handles_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "rate limit"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    hunter = GitHubBountyHunter(labels=["bounty"], client=client)
    items = hunter.fetch()
    assert items == []
    assert len(hunter.errors) == 1
