import httpx

from earn_radar.config import FiltersConfig
from earn_radar.hunters.devpool_hunter import DevPoolHunter
from earn_radar.scan_report import write_scan_report


def listing(number, *, day=1, **overrides):
    return {
        'url': f'https://github.com/example/tools/issues/{number}',
        'title': 'Fix the Python parser',
        'body': 'Fix the Python parser for quoted fields and add regression tests.',
        'state': 'open', 'assignees': [], 'labels': ['Price: 100 USD'],
        'updated_at': f'2026-12-{day:02}T00:00:00Z', **overrides,
    }


def issue(**overrides):
    return {
        'id': 123, 'title': 'Fix the Python parser', 'state': 'open',
        'body': 'Update the Python parser to handle escaped line endings and add fixture coverage.',
        'labels': [{'name': 'Price: 20 USD'}], 'assignees': [], 'comments': 0, **overrides,
    }


def test_devpool_uses_current_terms_and_keeps_price_for_review(tmp_path):
    verified = []

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            assert 'Authorization' not in request.headers
            return httpx.Response(200, json=[
                listing(1, day=1), listing(2, day=3), listing(3, day=4, assignees=['worker']),
                listing(1, day=2), listing(4, day=5, url='https://example.org/issues/4'),
            ])
        if request.url.path.endswith('/comments'):
            return httpx.Response(200, json=[])
        verified.append(request.url.path)
        return httpx.Response(200, json=issue(state='closed') if request.url.path.endswith('/2') else issue())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), limit=2, client=client)
        leads = hunter.fetch()
    assert verified == ['/repos/example/tools/issues/2', '/repos/example/tools/issues/1']
    assert not hunter.errors
    report_path = tmp_path / 'scan.json'
    report = write_scan_report(report_path, [], devpool_leads=leads)
    [row] = report['candidates']
    assert row['source'] == 'devpool'
    assert row['url'] == 'https://github.com/example/tools/issues/1'
    assert row['category'] == 'review_needed' and row['research_lead']
    assert row['advertised_price'] == 'Price: 20 USD'
    assert row['reward_usd'] is None and row['hourly_usd'] is None
    assert write_scan_report(report_path, [], devpool_leads=leads)['unchanged'] == 1


def test_devpool_excludes_unavailable_but_accepts_small_rewards_and_all_technologies():
    issues = {
        1: issue(assignees=[{'login': 'worker'}]),
        2: issue(labels=[{'name': 'Price: 0.5 USD'}]),
        3: issue(locked=True),
        4: issue(body='Update the Python parser for new lines. Contributors must pay a deposit.'),
        5: issue(title='Fix the C compiler', body='Implement nested include path handling for the C compiler.'),
        6: issue(labels=[]),
    }

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[listing(number) for number in issues])
        if request.url.path.endswith('/comments'):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=issues[int(request.url.path.rsplit('/', 1)[-1])])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), limit=len(issues), client=client)
        leads = hunter.fetch()
    assert {lead.url.rsplit('/', 1)[-1] for lead in leads} == {'2', '5'}
    assert next(lead for lead in leads if lead.url.endswith('/2')).price_label == 'Price: 0.5 USD'


def test_devpool_keeps_partial_results_and_stops_on_github_rate_limit():
    calls = []

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[listing(1, day=3), listing(2, day=2), listing(3)])
        if request.url.path.endswith('/comments'):
            return httpx.Response(200, json=[])
        calls.append(request.url.path)
        if len(calls) > 1:
            return httpx.Response(429)
        return httpx.Response(200, json=issue())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), client=client)
        assert len(hunter.fetch()) == 1
        assert len(calls) == 2
        assert any('HTTP 429' in error for error in hunter.errors)


def test_devpool_filters_stack_and_scope_before_applying_fetch_limit():
    feed = [
        listing(1, day=5, title='Bitcoin network plan',
                body='Plan an early launch with community guides and network monitoring.'),
        listing(2, day=3, title='Fix Python parser',
                body='Fix Python parser escaping and add regression tests for quoted fields.'),
        listing(3, day=4, title='Improve Rust runtime',
                body='Improve the Rust runtime and add a regression test for async tasks.'),
    ]
    calls = []

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=feed)
        if request.url.path.endswith('/comments'):
            return httpx.Response(200, json=[])
        calls.append(request.url.path)
        number = int(request.url.path.rsplit('/', 1)[-1])
        return httpx.Response(200, json=issue(
            id=number, title=feed[number - 1]['title'], body=feed[number - 1]['body'],
            labels=[{'name': 'Price: 25 USD'}],
        ))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(target_stacks=['python']), limit=1, client=client)
        leads = hunter.fetch()

    assert calls == ['/repos/example/tools/issues/2']
    assert len(leads) == 1 and leads[0].url.endswith('/2')


def test_devpool_excludes_claimed_restricted_and_completed_issues():
    comments = {
        1: [{'body': '/start', 'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'worker'}}],
        2: [{'body': 'You must be a core team member, or an administrator to start this task',
             'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'ubiquity-os'}}],
        3: [
            {'body': '/start', 'created_at': '2026-12-13T00:00:00Z', 'user': {'login': 'worker'}},
            {'body': '/stop', 'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'worker'}},
        ],
        4: [{'body': 'External contributors are not eligible for rewards at this time.',
             'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'maintainer'}}],
        5: [{'body': 'Parked: changed candidate review found the task already satisfied on its base.',
             'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'ubiquity-sentinel'}}],
        6: [{'body': 'Implemented in PR: #123',
             'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'worker'}}],
        7: [],
        8: [
            {'body': '/start', 'created_at': '2026-12-13T00:00:00Z', 'user': {'login': 'alice'}},
            {'body': '/stop', 'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'bob'}},
        ],
        9: [
            {'body': '/start', 'created_at': '2026-12-13T00:00:00Z', 'user': {'login': 'kingsley-einstein'}},
            {'body': '@kingsley-einstein you have shown no activity and have been disqualified from this task.',
             'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'ubiquity-os[bot]'}}
        ],
        10: [],
        11: [],
        12: [
            {'body': '/start', 'created_at': '2026-12-13T00:00:00Z'},
            {'body': '/stop', 'created_at': '2026-12-14T00:00:00Z'},
        ],
        13: [
            {'body': '/start', 'created_at': '2026-12-13T00:00:00Z', 'user': {'login': 'alice'}},
            {'body': '@alice you have shown no activity and have been disqualified from this task.',
             'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'maintainer'}}
        ],
        14: [{'body': 'PR submitted: #210', 'created_at': '2026-12-14T00:00:00Z', 'user': {'login': 'worker'}}],
    }

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[listing(number) for number in comments])
        if request.url.path.endswith('/comments'):
            number = int(request.url.path.split('/')[-2])
            return httpx.Response(200, json=comments[number])
        number = int(request.url.path.rsplit('/', 1)[-1])
        bodies = {
            10: 'External contributors are not eligible for rewards at this time.',
            11: 'Implemented in PR #1010.',
        }
        return httpx.Response(200, json=issue(
            id=number, comments=len(comments[number]), body=bodies.get(number, issue()['body']),
        ))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), limit=20, client=client)
        leads = hunter.fetch()

    assert sorted(lead.url.rsplit('/', 1)[-1] for lead in leads) == ['3', '7', '9']


def test_devpool_requires_successful_comment_check_before_showing_lead():
    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[listing(1)])
        if request.url.path.endswith('/comments'):
            return httpx.Response(403)
        return httpx.Response(200, json=issue())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), client=client)
        assert hunter.fetch() == []
    assert any('HTTP 403' in error for error in hunter.errors)


def test_devpool_paginates_comment_history_before_resolving_claims():
    comments = [
        {'body': '/start' if index == 0 else 'ordinary update',
         'created_at': '2026-12-01T00:00:00Z',
         'user': {'login': 'worker'}}
        for index in range(1000)
    ]
    pages = []

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[listing(1)])
        if request.url.path.endswith('/comments'):
            page = int(request.url.params['page'])
            pages.append(page)
            start = (page - 1) * 100
            return httpx.Response(200, json=comments[start:start + 100])
        return httpx.Response(200, json=issue(comments=len(comments)))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), client=client)
        assert hunter.fetch() == []

    assert pages == list(range(1, 11))
    assert not hunter.errors


def test_devpool_stops_batch_when_comment_check_is_rate_limited():
    issue_paths = []

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[listing(1, day=3), listing(2, day=2), listing(3, day=1)])
        if request.url.path.endswith('/comments'):
            if request.url.path.endswith('/2/comments'):
                return httpx.Response(429)
            return httpx.Response(200, json=[])
        issue_paths.append(request.url.path)
        number = int(request.url.path.rsplit('/', 1)[-1])
        return httpx.Response(200, json=issue(id=number))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), client=client)
        leads = hunter.fetch()

    assert [lead.url.rsplit('/', 1)[-1] for lead in leads] == ['1']
    assert issue_paths == ['/repos/example/tools/issues/1', '/repos/example/tools/issues/2']
    assert any('HTTP 429' in error for error in hunter.errors)
