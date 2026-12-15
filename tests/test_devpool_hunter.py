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
        'labels': [{'name': 'Price: 20 USD'}], 'assignees': [], **overrides,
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


def test_devpool_excludes_unavailable_and_mismatched_issues():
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
        return httpx.Response(200, json=issues[int(request.url.path.rsplit('/', 1)[-1])])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), limit=len(issues), client=client)
        assert hunter.fetch() == []


def test_devpool_keeps_partial_results_and_stops_on_github_rate_limit():
    calls = []

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[listing(1, day=3), listing(2, day=2), listing(3)])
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
        calls.append(request.url.path)
        number = int(request.url.path.rsplit('/', 1)[-1])
        return httpx.Response(200, json=issue(
            id=number, title=feed[number - 1]['title'], body=feed[number - 1]['body'],
            labels=[{'name': 'Price: 25 USD'}],
        ))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = DevPoolHunter(filters=FiltersConfig(), limit=1, client=client)
        leads = hunter.fetch()

    assert calls == ['/repos/example/tools/issues/2']
    assert len(leads) == 1 and leads[0].url.endswith('/2')
