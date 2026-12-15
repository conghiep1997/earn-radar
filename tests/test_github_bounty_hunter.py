"""Unit tests for GitHubBountyHunter with mocked HTTP transport."""

import time

import httpx
import pytest

from earn_radar.qualification import parse_reward
from earn_radar.hunters.github_bounty_hunter import (
    _SOURCE_URL_RE,
    GitHubBountyHunter,
    parse_reward_usd,
)


@pytest.fixture
def no_search_pacing(monkeypatch) -> None:
    monkeypatch.setattr(GitHubBountyHunter, "SEARCH_REQUEST_INTERVAL_SECONDS", 0.0)


def test_parse_reward_usd() -> None:
    assert parse_reward_usd("[$150] Fix memory leak") == 150.0
    assert parse_reward_usd("Reward: USD 250") == 250.0
    assert parse_reward_usd("Bounty 1,200$") == 1200.0
    assert parse_reward_usd("$0 then $200") is None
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


def test_github_bounty_hunter_handles_http_error_without_leaking_token(caplog, monkeypatch) -> None:
    token = "ghs_sensitive_test_token_123"
    monkeypatch.setattr(time, "sleep", lambda _: None)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"message": f"API rate limit exceeded for search {'x' * 180}{token}"},
            headers={
                "X-RateLimit-Resource": "search",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": "1800000000",
                "Retry-After": token,
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    hunter = GitHubBountyHunter(labels=["bounty"], token=token, client=client)
    items = hunter.fetch()
    assert items == []
    assert len(hunter.errors) == 1
    assert "API rate limit exceeded for search" in hunter.errors[0]
    assert "x-ratelimit-resource=search" in hunter.errors[0]
    assert "x-ratelimit-remaining=0" in hunter.errors[0]
    assert "[redacted]" in hunter.errors[0]
    assert token not in hunter.errors[0]
    assert token[:12] not in hunter.errors[0]
    assert token not in caplog.text
    assert token[:12] not in caplog.text


def test_github_bounty_hunter_handles_deep_error_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, content=("[" * 1500 + "]" * 1500).encode())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    hunter = GitHubBountyHunter(labels=["bounty"], client=client)
    assert hunter.fetch() == []
    assert len(hunter.errors) == 1
    assert "HTTP 403" in hunter.errors[0]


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


def test_reward_parser_context_currency_and_mirror_amounts() -> None:
    assert parse_reward('BOUNTY: add support for Google Palm2 API in TypeScript') == (None, '', 'unknown', False)
    assert parse_reward_usd("[$925] Python task\nReward: 10 USDC") is None
    assert parse_reward_usd("Reward: 15 USDT") is None
    assert parse_reward_usd("Bounty: 30 points") is None
    assert parse_reward_usd("Bounty: 1000 sats") is None
    assert parse_reward_usd("The company raised $200000") is None
    assert parse_reward_usd("Prize pool: $5000") is None
    assert parse_reward_usd("Bounty: up to $100") is None
    assert parse_reward_usd("Bounty: $5 or $10") is None


def test_refresh_replaces_mirror_evidence_and_preserves_work_state() -> None:
    from earn_radar.hunters.base import Opportunity
    from earn_radar.hunters.github_bounty_hunter import refresh_github_opportunity
    old = Opportunity(source='github_bounty', external_id='7', kind='bounty', title='old',
        url='https://github.com/acme/tool/issues/7', created_at='', status='in_progress',
        reward_confirmed=True, reward_usd=925, upfront_cost=False)
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/repos/acme/tool/issues/7'
        return httpx.Response(200, json={'title': 'Python fix', 'state': 'closed',
            'body': 'Reward: 10 USDC', 'labels': [{'name': 'python'}]})
    fresh = refresh_github_opportunity(old, httpx.Client(transport=httpx.MockTransport(handler)))
    assert fresh.reward_usd is None
    assert fresh.payout_type == 'token'
    assert fresh.source_state == 'closed'
    assert fresh.status == 'in_progress'
    assert fresh.upfront_cost is None
    assert fresh.verified_at


def test_refresh_failure_rejects_unverified_issue() -> None:
    import pytest
    from earn_radar.hunters.base import Opportunity
    from earn_radar.hunters.github_bounty_hunter import refresh_github_opportunity
    opp = Opportunity(source='github_bounty', external_id='7', kind='bounty', title='old',
        url='https://github.com/acme/tool/issues/7', created_at='')
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403))) as client:
        with pytest.raises(ValueError, match='Unable to verify'):
            refresh_github_opportunity(opp, client)


def test_mirror_repo_is_canonical_and_state_unknown() -> None:
    payload = {'items': [dict(id=1, title='Python fix', state='open',
        html_url='https://github.com/mirror/tasks/issues/1',
        repository_url='https://api.github.com/repos/mirror/tasks',
        body='Original: https://github.com/upstream/core/issues/5\nReward: 10 USDC',
        created_at='2026-12-14T00:00:00Z')]}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200,json=payload))) as client:
        result = GitHubBountyHunter(labels=['bounty'], client=client).fetch()[0]
    assert result.repo_or_company == 'upstream/core'
    assert result.source_state == 'unknown'
    assert result.verified_at is None


def _issue(number: int, *, labels=None) -> dict:
    return dict(id=number, title=f'Python bounty {number}', state='open',
                html_url=f'https://github.com/example/python/issues/{number}',
                repository_url='https://api.github.com/repos/example/python',
                body='Reward: $10', labels=labels or [], created_at='2026-12-14T00:00:00Z')


def test_pagination_discovers_older_issues_and_deduplicates_searches(no_search_pacing) -> None:
    calls = []

    def handler(request):
        query, page = request.url.params['q'], int(request.url.params['page'])
        calls.append((query, page, request.url.params['sort']))
        batches = [[_issue(1), _issue(2)], [_issue(2), _issue(3)]]
        return httpx.Response(200, json={'items': batches[page - 1], 'total_count': 3})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=['bounty'], queries=['"algora.io" in:body'],
                                    per_page=2, max_pages=2, client=client)
        rows = hunter.fetch()
    assert {row.external_id for row in rows} == {'1', '2', '3'}
    assert len(calls) == 4
    assert all(sort == 'updated' for _, _, sort in calls)
    assert all(query.startswith('is:issue is:open ') for query, _, _ in calls)
    assert not hunter.errors


def test_text_search_finds_bounty_without_discovery_label() -> None:
    seen = []

    def handler(request):
        seen.append(request.url.params['q'])
        return httpx.Response(200, json={'items': [_issue(7)]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = GitHubBountyHunter(labels=[], queries=['bounty USDC in:title,body'], client=client).fetch()
    assert seen == ['is:issue is:open -label:"paid" bounty USDC in:title,body']
    assert [row.external_id for row in rows] == ['7']


@pytest.mark.parametrize('response', [
    httpx.Response(503),
    httpx.Response(200, json={'items': [_issue(10)], 'incomplete_results': True}),
    httpx.Response(200, json={'items': {}}),
    httpx.Response(200, json={'items': [None]}),
    httpx.Response(200, json={'items': [{'title': 42, 'html_url': 'https://github.com/a/b/issues/1'}]}),
])
def test_failed_query_page_stops_but_other_queries_continue(response, no_search_pacing) -> None:
    calls = []

    def handler(request):
        query, page = request.url.params['q'], int(request.url.params['page'])
        calls.append((query, page))
        if ' label:"bounty"' in query and page == 2:
            return response
        if ' label:"bounty"' in query:
            return httpx.Response(200, json={'items': [_issue(1)]})
        return httpx.Response(200, json={'items': [_issue(9)], 'total_count': 1})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=['bounty'], queries=['bounty USD'],
                                    per_page=1, max_pages=3, client=client)
        rows = hunter.fetch()
    incomplete_page = response.status_code == 200 and response.json().get('incomplete_results') is True
    expected_ids = {'1', '9', '10'} if incomplete_page else {'1', '9'}
    assert {row.external_id for row in rows} == expected_ids
    assert len(hunter.errors) == 1
    assert 'page 2' in hunter.errors[0]
    assert len(calls) == 3


def test_request_budget_and_open_issue_guard(no_search_pacing) -> None:
    calls = []

    def handler(request):
        calls.append(request)
        closed = _issue(2)
        closed['state'] = 'closed'
        pull_request = _issue(3)
        pull_request['pull_request'] = {}
        return httpx.Response(200, json={'items': [_issue(1), closed, pull_request]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=['bounty USD', 'bounty USD'],
                                    per_page=3, max_pages=2, client=client)
        rows = hunter.fetch()
    assert len(calls) == 2
    assert [row.external_id for row in rows] == ['1']


@pytest.mark.parametrize('options', [{'per_page': 101}, {'max_pages': 11}, {'max_pages': 0}])
def test_hunter_rejects_unbounded_search_options(options) -> None:
    with pytest.raises(ValueError):
        GitHubBountyHunter(**options)


@pytest.mark.parametrize('status', [403, 429])
def test_rate_limit_aborts_remaining_queries_and_resets_on_next_fetch(status, monkeypatch) -> None:
    calls = []
    limited = True
    monkeypatch.setattr(time, "sleep", lambda _: None)

    def handler(request):
        calls.append(request)
        if limited:
            return httpx.Response(status)
        return httpx.Response(200, json={'items': [_issue(9)]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=['bounty', 'paid'], queries=['bounty USD'], client=client)
        assert hunter.fetch() == []
        expected_first_fetch_calls = 3 if status == 429 else 1
        assert len(calls) == expected_first_fetch_calls and len(hunter.errors) == 1
        limited = False
        assert len(hunter.fetch()) == 1
        assert len(calls) == expected_first_fetch_calls + 2
        assert not hunter.errors


def test_secondary_rate_limit_retries_after_retry_after(monkeypatch, no_search_pacing) -> None:
    calls = []
    waits = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                403,
                json={"message": "You have exceeded a secondary rate limit."},
                headers={"Retry-After": "17"},
            )
        return httpx.Response(200, json={"items": [_issue(9)]})

    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=["bounty USD"], client=client)
        rows = hunter.fetch()

    assert len(calls) == 2
    assert waits == [17]
    assert [row.external_id for row in rows] == ["9"]
    assert not hunter.errors


def test_search_requests_are_spaced_to_stay_under_search_limit(monkeypatch) -> None:
    clock = [0.0]
    waits = []
    request_times = []

    def sleep(delay: float) -> None:
        waits.append(delay)
        clock[0] += delay

    def handler(request):
        request_times.append(clock[0])
        return httpx.Response(200, json={"items": []})

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", sleep)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=["python", "javascript"], client=client)
        assert hunter.fetch() == []

    assert request_times == [0.0, 2.1]
    assert waits == [2.1]


def test_secondary_rate_limit_uses_exponential_backoff_until_success(monkeypatch, no_search_pacing) -> None:
    calls = []
    waits = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(403, json={"message": "You have exceeded a secondary rate limit."})
        return httpx.Response(200, json={"items": [_issue(9)]})

    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=["bounty USD"], client=client)
        rows = hunter.fetch()

    assert len(calls) == 3
    assert waits == [60, 120]
    assert [row.external_id for row in rows] == ["9"]
    assert not hunter.errors


def test_repeated_secondary_rate_limit_uses_exponential_backoff_then_stops(monkeypatch, no_search_pacing) -> None:
    calls = []
    waits = []

    def handler(request):
        calls.append(request)
        return httpx.Response(403, json={"message": "You have exceeded a secondary rate limit."})

    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=["bounty USD"], client=client)
        assert hunter.fetch() == []

    assert len(calls) == 3
    assert waits == [60, 120]
    assert len(hunter.errors) == 1


def test_primary_rate_limit_waits_until_reset(monkeypatch, no_search_pacing) -> None:
    calls = []
    waits = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1025"})
        return httpx.Response(200, json={"items": [_issue(9)]})

    monkeypatch.setattr(time, "time", lambda: 1000)
    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=["bounty USD"], client=client)
        rows = hunter.fetch()

    assert len(calls) == 2
    assert waits == [25]
    assert [row.external_id for row in rows] == ["9"]
    assert not hunter.errors


@pytest.mark.parametrize(
    "headers",
    [
        {"Retry-After": "-1"},
        {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "999"},
    ],
)
def test_expired_rate_limit_hints_use_minimum_wait(headers, monkeypatch, no_search_pacing) -> None:
    calls = []
    waits = []

    def handler(request):
        calls.append(request)
        return httpx.Response(403, json={"message": "You have exceeded a secondary rate limit."}, headers=headers)

    monkeypatch.setattr(time, "time", lambda: 1000)
    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=["bounty USD"], client=client)
        assert hunter.fetch() == []

    assert len(calls) == 3
    assert waits == [60, 120]
    assert len(hunter.errors) == 1


def test_retry_after_over_budget_defers_without_sleeping(monkeypatch, no_search_pacing) -> None:
    calls = []
    waits = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            403,
            json={"message": "You have exceeded a secondary rate limit."},
            headers={"Retry-After": "999999999999"},
        )

    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=["bounty USD"], client=client)
        assert hunter.fetch() == []

    assert len(calls) == 1
    assert waits == []
    assert "per-scan wait budget" in hunter.errors[0]


def test_rate_limit_wait_budget_is_shared_across_search_pages(monkeypatch, no_search_pacing) -> None:
    calls = []
    waits = []
    first_page_two_queries = {
        "python": {"items": [_issue(1)], "total_count": 2},
        "javascript": {"items": [_issue(2)], "total_count": 2},
    }

    def handler(request):
        query = request.url.params["q"].split()[-1]
        page = int(request.url.params["page"])
        calls.append((query, page))
        if page == 1:
            return httpx.Response(200, json=first_page_two_queries[query])
        if query == "python" and calls.count((query, page)) == 1:
            return httpx.Response(
                403,
                json={"message": "You have exceeded a secondary rate limit."},
                headers={"Retry-After": "100"},
            )
        if query == "python":
            return httpx.Response(200, json={"items": [_issue(3)]})
        return httpx.Response(
            403,
            json={"message": "You have exceeded a secondary rate limit."},
            headers={"Retry-After": "100"},
        )

    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(
            labels=[], queries=["python", "javascript"], per_page=1, max_pages=2, client=client,
        )
        rows = hunter.fetch()

    assert calls == [
        ("python", 1), ("javascript", 1), ("python", 2), ("python", 2),
        ("javascript", 2), ("javascript", 2),
    ]
    assert waits == [100, 100]
    assert {row.external_id for row in rows} == {"1", "2", "3"}
    assert "per-scan wait budget" in hunter.errors[0]


def test_rate_limit_wait_budget_allows_five_cooldowns(monkeypatch, no_search_pacing) -> None:
    queries = [f"query-{index}" for index in range(1, 7)]
    calls = []
    waits = []

    def handler(request):
        query = request.url.params["q"].split()[-1]
        calls.append(query)
        if query == "query-6" or calls.count(query) == 1:
            return httpx.Response(
                403,
                json={"message": "You have exceeded a secondary rate limit."},
            )
        return httpx.Response(200, json={"items": []})

    monkeypatch.setattr(time, "sleep", waits.append)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=queries, client=client)
        assert hunter.fetch() == []

    assert calls == [
        "query-1", "query-1", "query-2", "query-2", "query-3", "query-3",
        "query-4", "query-4", "query-5", "query-5", "query-6",
    ]
    assert waits == [60.0] * 5
    assert len(hunter.errors) == 1
    assert "300s per-scan wait budget" in hunter.errors[0]


def test_github_discovery_defensively_skips_already_paid_rows():
    def handler(request):
        assert '-label:"paid"' in request.url.params['q']
        return httpx.Response(200, json={'items': [_issue(1, labels=[{'name': 'Paid'}]), _issue(2)]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = GitHubBountyHunter(labels=['paid', 'bounty'], client=client).fetch()
    assert [row.external_id for row in rows] == ['2']


def test_first_pages_have_priority_before_a_rate_limit(monkeypatch):
    calls = []
    monkeypatch.setattr(time, "sleep", lambda _: None)

    def handler(request):
        query, page = request.url.params['q'], int(request.url.params['page'])
        calls.append((query.split()[-1], page))
        if page > 1:
            return httpx.Response(429)
        return httpx.Response(200, json={'items': [_issue(len(calls))], 'total_count': 2})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=[], queries=['python', 'typescript', 'javascript'],
                                    per_page=1, max_pages=2, client=client)
        rows = hunter.fetch()
    assert calls == [
        ('python', 1), ('typescript', 1), ('javascript', 1),
        ('python', 2), ('python', 2), ('python', 2),
    ]
    assert [row.external_id for row in rows] == ['1', '2', '3']
    assert len(hunter.errors) == 1


@pytest.mark.parametrize('malformed', [
    {'comments': 'invalid'}, {'state': []}, {'labels': None}, {'labels': 0},
])
def test_malformed_search_row_preserves_valid_rows_and_pagination(malformed, no_search_pacing):
    def handler(request):
        if request.url.params['page'] == '1':
            bad_row = dict(_issue(1), **malformed)
            return httpx.Response(200, json={'items': [bad_row, _issue(2)], 'total_count': 3})
        return httpx.Response(200, json={'items': [_issue(3)], 'total_count': 3})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = GitHubBountyHunter(labels=['bounty'], per_page=2, client=client)
        rows = hunter.fetch()
    assert [row.external_id for row in rows] == ['2', '3']
    assert len(hunter.errors) == 1
    assert 'malformed' in hunter.errors[0]
