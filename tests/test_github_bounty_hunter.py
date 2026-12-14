"""Unit tests for GitHubBountyHunter with mocked HTTP transport."""

import httpx

from earn_radar.hunters.github_bounty_hunter import (
    _SOURCE_URL_RE,
    GitHubBountyHunter,
    parse_reward_usd,
)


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


def test_source_url_re_unwraps_mirror_variants() -> None:
    cases = [
        ("Source URL: https://github.com/acme/cli/issues/123", "https://github.com/acme/cli/issues/123"),
        (
            "**Source URL:** [Upstream Issue](https://github.com/org-1/my.repo_2/issues/45)",
            "https://github.com/org-1/my.repo_2/issues/45",
        ),
        ("Original: https://github.com/foo/bar/issues/9", "https://github.com/foo/bar/issues/9"),
        ("Enlace: https://github.com/foo/bar/issues/10", "https://github.com/foo/bar/issues/10"),
        ("原始链接: https://github.com/foo/bar/issues/11", "https://github.com/foo/bar/issues/11"),
    ]
    for body, expected_url in cases:
        match = _SOURCE_URL_RE.search(body)
        assert match is not None, f"Expected match for {body!r}"
        assert match.group(1) == expected_url

    assert _SOURCE_URL_RE.search("Related to https://github.com/foo/bar/issues/99") is None


def test_github_bounty_hunter_unwraps_bounty_plaza_source_url() -> None:
    payload = {
        "items": [
            {
                "id": 9002,
                "title": "[$250] Fix parser edge case",
                "html_url": "https://github.com/bounty-plaza/bounties/issues/77",
                "repository_url": "https://api.github.com/repos/bounty-plaza/bounties",
                "body": (
                    "Mirrored by bounty-plaza.\n"
                    "Source URL: https://github.com/upstream-org/core-lib/issues/321\n"
                    "Reward: $250"
                ),
                "labels": [{"name": "bounty"}, {"name": "python"}],
                "comments": 1,
                "created_at": "2026-12-14T02:00:00Z",
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    hunter = GitHubBountyHunter(labels=["bounty"], per_page=5, client=client)
    items = hunter.fetch()

    assert len(items) == 1
    assert items[0].url == "https://github.com/upstream-org/core-lib/issues/321"
    assert items[0].reward_usd == 250.0
