import httpx

from earn_radar.config import FiltersConfig
from earn_radar.hunters.issuehunt_hunter import IssueHuntHunter
from earn_radar.qualification import extract_evidence, qualify


def _card(owner, repo, number, title, amount, *, status='Funded'):
    return (
        '<div class="list-group-item">'
        f'<a href="/r/{owner}/{repo}/issues/{number}">{title}</a>'
        f'<span class="badge">{status}</span><div class="text-center"><strong><span class="strong"><span>$</span>{amount:.2f}</span></strong></div></div>'
    )


def _issue(issue_id, owner, repo, number, title, state='open'):
    return {
        'id': issue_id,
        'title': title,
        'state': state,
        'html_url': f'https://github.com/{owner}/{repo}/issues/{number}',
        'repository_url': f'https://api.github.com/repos/{owner}/{repo}',
        'labels': [{'name': 'python'}],
        'body': 'Improve Python support.',
        'created_at': '2026-12-14T00:00:00Z',
    }


def test_issuehunt_funding_pool_is_not_misreported_as_individual_payout():
    calls = []
    pages = {
        1: ''.join([
            _card('acme', 'python-tool', 1, 'Python feature', 20),
            _card('acme', 'python-tool', 2, 'Small task', 0.99),
            _card('acme', 'python-tool', 3, 'Closed task', 10),
            _card('acme', 'python-tool', 4, 'Not funded', 50, status='Open'),
        ]),
        2: _card('acme', 'python-tool', 5, 'Second Python feature', 30),
    }

    def handler(request):
        calls.append(str(request.url))
        if request.url.host == 'oss.issuehunt.io':
            page = int(request.url.params.get('page', '1'))
            return httpx.Response(200, text=pages.get(page, ''))
        number = int(request.url.path.rsplit('/', 1)[-1])
        state = 'closed' if number == 3 else 'open'
        return httpx.Response(200, json=_issue(
            1000 + number, 'acme', 'python-tool', number,
            'Python task' if number != 5 else 'Second Python task', state,
        ))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = IssueHuntHunter(limit=3, client=client)
        rows = hunter.fetch()

    assert len(rows) == 3
    assert {row.external_id for row in rows} == {'1001', '1002', '1005'}
    assert all(row.source == 'github_bounty' and row.source_state == 'open' for row in rows)
    assert {row.funding_pool_usd for row in rows} == {0.99, 20, 30}
    assert all(row.reward_usd is None and not row.reward_confirmed for row in rows)
    qualified = [qualify(extract_evidence(row), FiltersConfig()) for row in rows]
    assert all(row.category == 'review_needed' for row in qualified)
    assert all('individual payout share' in ' '.join(row.classification_reasons) for row in qualified)
    assert len([url for url in calls if 'api.github.com' in url]) == 4


def test_issuehunt_stops_verifying_after_github_rate_limit():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if request.url.host == 'oss.issuehunt.io':
            return httpx.Response(200, text=''.join(
                _card('acme', 'python-tool', n, f'Python task {n}', 20) for n in (1, 2, 3)
            ))
        return httpx.Response(403)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = IssueHuntHunter(client=client)
        assert hunter.fetch() == []
    assert len(calls) == 2
    assert any('rate limit' in message.lower() for message in hunter.errors)


def test_issuehunt_follows_moved_issue_and_only_reports_transient_error():
    def handler(request):
        if request.url.host == 'oss.issuehunt.io':
            return httpx.Response(200, text=(
                _card('old', 'project', 1, 'Moved task', 20)
                + _card('old', 'project', 2, 'Unavailable task', 20)
                + _card('old', 'project', 3, 'Temporarily unavailable task', 20)
            ) if request.url.params['page'] == '1' else '')
        if request.url.path == '/repos/old/project/issues/1':
            return httpx.Response(301, headers={'Location': 'https://api.github.com/repositories/10/issues/1'})
        if request.url.path == '/repositories/10/issues/1':
            return httpx.Response(200, json=_issue(101, 'new', 'project', 1, 'Moved task'))
        if request.url.path == '/repos/old/project/issues/3':
            return httpx.Response(503)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = IssueHuntHunter(client=client)
        [issue] = hunter.fetch()

    assert issue.url == 'https://github.com/new/project/issues/1'
    assert issue.repo_or_company == 'new/project'
    assert issue.funding_pool_usd == 20
    assert not issue.reward_confirmed
    assert len(hunter.errors) == 1 and 'HTTP 503' in hunter.errors[0]


def test_issuehunt_changed_page_is_reported():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text='No listings'))) as client:
        hunter = IssueHuntHunter(client=client)
        assert hunter.fetch() == []
    assert hunter.errors


def test_funded_candidates_show_public_pool_and_skip_archived_repositories():
    def handler(request):
        if request.url.host == 'oss.issuehunt.io':
            return httpx.Response(200, text=(
                _card('acme', 'app', 1, 'Funded frontend fix', 1)
                + _card('acme', 'legacy', 2, 'Funded legacy fix', 42)
            ) if request.url.params['page'] == '1' else '')
        if request.url.path == '/repos/acme/app/issues/1':
            return httpx.Response(200, json=_issue(101, 'acme', 'app', 1, 'Funded frontend fix'))
        if request.url.path == '/repos/acme/legacy/issues/2':
            return httpx.Response(200, json=_issue(102, 'acme', 'legacy', 2, 'Funded legacy fix'))
        return httpx.Response(200, json={
            'archived': request.url.path.endswith('/legacy'), 'disabled': False, 'private': False,
        })

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = IssueHuntHunter(client=client)
        [issue] = hunter.fetch_funded_candidates()
    assert issue.url == 'https://github.com/acme/app/issues/1'
    assert issue.funding_pool_usd == 1
    assert not issue.reward_confirmed


def test_issuehunt_reads_pool_from_price_node_not_title_and_deduplicates_urls():
    calls = []
    html = _card('acme', 'python-tool', 8, 'Support $900 invoice', 20)
    duplicate_html = _card('acme', 'python-tool', 8, 'Support $900 invoice', 20)

    def handler(request):
        calls.append(str(request.url))
        if request.url.host == 'oss.issuehunt.io':
            page = int(request.url.params.get('page', '1'))
            return httpx.Response(200, text=html if page == 1 else duplicate_html if page == 2 else '')
        return httpx.Response(200, json=_issue(1008, 'acme', 'python-tool', 8, 'Python issue'))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = IssueHuntHunter(limit=5, client=client)
        rows = hunter.fetch()

    assert len(rows) == 1 and rows[0].funding_pool_usd == 20
    assert len([url for url in calls if 'api.github.com' in url]) == 1
