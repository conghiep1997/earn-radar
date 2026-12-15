import httpx

from earn_radar.hunters.opire_board_hunter import BOARD_URL, OpireBoardHunter


def test_board_links_are_deduplicated_bounded_and_verified_from_github(monkeypatch):
    monkeypatch.setenv('GITHUB_TOKEN', 'test-token')
    requests = []

    def handler(request):
        requests.append(request)
        if str(request.url) == BOARD_URL:
            assert 'Authorization' not in request.headers
            return httpx.Response(200, text='''$999 OPEN bounty
                https://github.com/acme/python/issues/1
                https://github.com/acme/python/issues/1
                https://github.com/acme/python/issues/2''')
        assert request.headers['Authorization'] == 'Bearer test-token'
        return httpx.Response(200, json={'id': 42, 'state': 'closed', 'title': 'Python task',
            'body': 'Reward: $2', 'created_at': '2026-12-14'})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = OpireBoardHunter(limit=1, client=client).fetch()
    assert len(requests) == 2
    assert len(result) == 1
    assert result[0].source == 'github_bounty'
    assert result[0].external_id == '42'
    assert result[0].source_state == 'closed'
    assert result[0].reward_usd == 2
    assert result[0].upfront_cost is None


def test_unverifiable_board_issue_is_not_returned_as_actionable():
    def handler(request):
        if str(request.url) == BOARD_URL:
            return httpx.Response(200, text='https://github.com/acme/python/issues/1')
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = OpireBoardHunter(client=client)
        assert hunter.fetch() == []
        assert len(hunter.errors) == 1
        assert 'HTTP 404' in hunter.errors[0]


def test_changed_or_unavailable_board_is_reported():
    for status in (200, 503):
        with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, text='No issue links'))) as client:
            hunter = OpireBoardHunter(client=client)
            assert hunter.fetch() == []
            assert hunter.errors


def test_opire_rejects_redirect_outside_github_api(monkeypatch):
    monkeypatch.setenv('GITHUB_TOKEN', 'test-token')

    def handler(request):
        if str(request.url) == BOARD_URL:
            return httpx.Response(200, text='https://github.com/acme/python/issues/1')
        assert request.url.host == 'api.github.com'
        return httpx.Response(301, headers={'Location': 'https://example.org/repositories/10/issues/1'})

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        hunter = OpireBoardHunter(client=client)
        assert hunter.fetch() == []
        assert 'HTTP 301' in hunter.errors[0]


def test_opire_skips_pull_request_mislabeled_as_issue():
    def handler(request):
        if str(request.url) == BOARD_URL:
            return httpx.Response(200, text='https://github.com/acme/python/issues/3')
        return httpx.Response(200, json={'id': 3, 'state': 'open', 'pull_request': {}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = OpireBoardHunter(client=client)
        assert hunter.fetch() == []
        assert hunter.errors == []


def test_github_rate_limit_stops_opire_candidate_verification():
    calls = []

    def handler(request):
        calls.append(request)
        if str(request.url) == BOARD_URL:
            return httpx.Response(200, text='https://github.com/acme/python/issues/1\nhttps://github.com/acme/python/issues/2')
        return httpx.Response(429)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = OpireBoardHunter(client=client)
        assert hunter.fetch() == []
    assert len(calls) == 2
    assert any('rate limit' in error.lower() for error in hunter.errors)
