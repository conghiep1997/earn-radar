from datetime import datetime, timezone
from decimal import Decimal
import json

import httpx
import pytest
from typer.testing import CliRunner

from earn_radar.cli import app
from earn_radar.config import FiltersConfig, SourcesConfig
from earn_radar.db import Database
from earn_radar.executor.bounty_prep import prep_bounty
from earn_radar.hunters.base import Opportunity
from earn_radar.hunters.gitpay_hunter import GitpayHunter, contributor_payout
from earn_radar.hunters.github_bounty_hunter import (
    GitHubBountyHunter, GitHubVerificationError, refresh_github_opportunity,
)
from earn_radar.notifier.dispatcher import Notifier, _format_message
from earn_radar.qualification import extract_evidence, qualify


@pytest.fixture
def funded_task():
    # The field names come from the public detail endpoint. The funded
    # values are synthetic because the live scan found no funded open task.
    return {
        'id': 1224, 'provider': 'github', 'private': False,
        'not_listed': False, 'status': 'open', 'state': 'funded',
        'url': 'https://github.com/example/project/issues/12',
        'paid': False, 'assigned': None, 'value': '10.00',
        'orders': [{'id': 17, 'paid': True, 'status': 'succeeded', 'amount': '10.00', 'currency': 'usd'}],
        'funded_at': datetime.now(timezone.utc).isoformat(),
    }


def test_gitpay_off_by_default():
    assert SourcesConfig().gitpay.enabled is False
    assert SourcesConfig().gitpay.payout_ready is False


@pytest.mark.parametrize(('changes', 'expected'), [
    ({}, Decimal('9.20')),
    ({'value': '5.00', 'orders': [{'id': 17, 'paid': True, 'status': 'succeeded', 'amount': '5.00', 'currency': 'usd'}]}, Decimal('4.60')),
    ({'orders': [{'id': 17, 'paid': False, 'status': 'open', 'amount': '10.00', 'currency': 'usd'}]}, None),
    ({'value': '20.00'}, None),
    ({'state': 'created'}, None),
    ({'state': 'claimed'}, None),
    ({'funded_at': None}, None),
    ({'status': 'closed'}, None),
    ({'paid': True}, None),
    ({'assigned': True}, None),
    ({'private': True}, None),
    ({'value': 'NaN'}, None),
    ({'value': '9e999999999', 'orders': [{'id': 17, 'paid': True, 'status': 'succeeded',
                                          'amount': '9e999999999', 'currency': 'usd'}]}, None),
])
def test_contributor_payout(funded_task, changes, expected):
    assert contributor_payout(funded_task | changes) == expected


def test_scan_list_prep_and_refresh_funding(tmp_path, monkeypatch, funded_task):
    timeline = []
    listing_available = True
    detail_requests = []
    issue = {
        'id': 1001, 'html_url': funded_task['url'], 'state': 'open',
        'title': 'Fix Python CSV export', 'created_at': '2026-01-01T00:00:00Z',
        'body': 'Fix the Python CSV exporter for UTF-8 filenames.\nNo upfront costs.\n'
                'Deliverable: corrected exporter\nAcceptance criteria: Unicode tests pass\nSubmission: open a PR',
        'labels': [{'name': 'python'}], 'assignees': [],
    }

    def route(request):
        path = request.url.path
        if path == '/tasks/list':
            assert request.url.params['status'] == 'open'
            assert request.url.params['hasBounty'] == 'true'
            rows = [funded_task] if listing_available else []
            return httpx.Response(200, json={'data': rows, 'totalCount': len(rows)})
        if path == '/tasks/fetch/1224':
            assert request.headers.get('Authorization') is None
            detail_requests.append(request)
            return httpx.Response(200, json=funded_task)
        if path.endswith('/timeline'):
            return httpx.Response(200, json=timeline)
        assert path == '/repos/example/project/issues/12'
        return httpx.Response(200, json=issue)

    client_class = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: client_class(transport=httpx.MockTransport(route), **kwargs))
    monkeypatch.setattr(GitHubBountyHunter, 'fetch', lambda self: [Opportunity(
        source='github_bounty', external_id='1001', kind='bounty', title=issue['title'],
        url=issue['html_url'], created_at=issue['created_at'],
        verified_at=datetime.now(timezone.utc).isoformat(), raw_json=json.dumps(issue),
    )])
    alerts = []

    def notify(self, opportunities):
        self.notified_ids = [opp.id for opp in opportunities]
        alerts.extend(_format_message(opp) for opp in opportunities)
        return len(opportunities)

    monkeypatch.setattr(Notifier, 'notify', notify)
    config = tmp_path / 'config.yaml'
    def configure(*, enabled=True, payout_ready=True):
        config.write_text(json.dumps({'sources': {
            'github_bounty': {'enabled': True}, 'remote_job': {'enabled': False},
            'gitpay': {'enabled': enabled, 'payout_ready': payout_ready},
        }}), encoding='utf-8')

    configure()
    db_path = tmp_path / 'scan.db'
    db = Database(db_path)
    db.migrate()
    db.upsert_opportunities([Opportunity(
        source='github_bounty', external_id='1001', kind='bounty', title=issue['title'],
        url=issue['html_url'], created_at=issue['created_at'], funding_pool_usd=100,
        raw_json=json.dumps(issue | {'issuehunt': {'funded': True, 'pool_usd': 100}}),
    )])
    db.prune_non_actionable()
    args = ['--config', str(config), '--db', str(db_path)]
    cli = CliRunner()
    scan = cli.invoke(app, ['scan', *args])
    assert scan.exit_code == 0, scan.output
    listed = cli.invoke(app, ['list', *args])
    assert listed.exit_code == 0 and 'Opportunities (1)' in listed.output
    assert 'Gitpay' in listed.output and '$9.20' in listed.output
    [candidate] = Database(db_path).list_opportunities(category='action_now')
    assert candidate.title == issue['title']
    assert candidate.reward_usd == 9.2
    assert cli.invoke(app, ['scan', *args]).exit_code == 0
    assert len(alerts) == 1
    assert 'Gitpay bounty: https://gitpay.me/#/task/1224' in alerts[0]
    workspace = prep_bounty(candidate, tmp_path / 'work', clone=False, gitpay_allowed=True)
    contents = workspace.read_text(encoding='utf-8')
    assert 'https://gitpay.me/#/task/1224' in contents
    assert '**Reward:** $9.20' in contents

    for enabled, payout_ready in [(False, True), (True, False)]:
        configure(enabled=enabled, payout_ready=payout_ready)
        before = len(detail_requests)
        listed = cli.invoke(app, ['list', *args])
        assert listed.exit_code == 0 and 'No opportunities found' in listed.output
        rejected = cli.invoke(app, ['prep-bounty', str(candidate.id), '--no-clone',
                                    '--workspaces', str(tmp_path / 'disabled'), *args])
        assert rejected.exit_code == 1 and 'Gitpay is disabled or payout setup' in rejected.output
        assert len(detail_requests) == before
        assert not (tmp_path / 'disabled').exists()
    configure()

    timeline.append({})
    with pytest.raises(ValueError, match='Task availability timeline is invalid'):
        prep_bounty(candidate, tmp_path / 'bad_timeline', clone=False, gitpay_allowed=True)
    timeline.clear()

    funded_task['deadline'] = False
    with pytest.raises(ValueError, match='deadline invalid'):
        prep_bounty(candidate, tmp_path / 'bad_deadline', clone=False, gitpay_allowed=True)
    funded_task.pop('deadline')

    funded_task['orders'][0]['status'] = 'refunded'
    with pytest.raises(ValueError, match='Payout is not confirmed'):
        prep_bounty(candidate, tmp_path / 'rejected', clone=False, gitpay_allowed=True)
    assert not (tmp_path / 'rejected').exists()
    issue['state'] = 'closed'
    with pytest.raises(ValueError, match='closed'):
        prep_bounty(candidate, tmp_path / 'closed', clone=False, gitpay_allowed=True)
    assert not (tmp_path / 'closed').exists()
    issue['state'] = 'open'
    listing_available = False
    monkeypatch.setattr(GitHubBountyHunter, 'fetch', lambda self: [])
    assert db.update_status(candidate.id, 'in_progress')
    result = cli.invoke(app, ['scan', *args])
    assert result.exit_code == 0, result.output
    assert not db.list_opportunities(category='action_now')
    retained = db.get_opportunity(candidate.id)
    assert retained.status == 'in_progress' and retained.source_state == 'open'
    assert retained.category == 'review_needed'
    assert 'No opportunities found' in cli.invoke(app, ['list', *args]).output


def test_gitpay_rate_limit_stops_pagination(monkeypatch):
    calls = []

    def route(request):
        calls.append(request)
        return httpx.Response(429, headers={'Retry-After': '60'})

    client_class = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: client_class(transport=httpx.MockTransport(route), **kwargs))
    hunter = GitpayHunter(limit=2, max_pages=3, payout_ready=False)
    assert hunter.fetch() == []
    assert len(calls) == 1
    assert hunter.rate_limited
    assert hunter.errors == ['Gitpay: HTTP 429 (Retry-After: 60)']


def test_github_response_cannot_supply_gitpay_evidence():
    url = 'https://github.com/example/project/issues/12'
    candidate = Opportunity(source='github_bounty', external_id='1001', kind='bounty',
                            title='Fix Python CSV export', url=url, created_at='2026-01-01T00:00:00Z')

    def route(request):
        assert request.url.path.endswith('/issues/12')
        return httpx.Response(200, json={
            'id': 1001, 'state': 'open', 'html_url': url,
            'gitpay': {'id': 1224, 'reward_usd': 100, 'payout_ready': True, 'open_pr_count': 0},
        })

    with httpx.Client(transport=httpx.MockTransport(route)) as client:
        fresh = refresh_github_opportunity(candidate, client)
    assert 'gitpay' not in json.loads(fresh.raw_json)
    assert fresh.reward_usd is None


@pytest.mark.parametrize(('missing', 'reason'), [
    ('Deliverable', 'Deliverable missing'),
    ('Acceptance criteria', 'Acceptance criteria missing'),
    ('Submission', 'Submission method missing'),
])
def test_gitpay_requires_complete_work_terms(missing, reason):
    now = datetime.now(timezone.utc).isoformat()
    url = 'https://github.com/example/project/issues/12'
    terms = {'Deliverable': 'fixed exporter', 'Acceptance criteria': 'Unicode tests pass', 'Submission': 'send a PR'}
    body = '\n'.join([
        'Fix the Python CSV exporter for UTF-8 filenames. No upfront costs.',
        *(f'{key}: {value}' for key, value in terms.items() if key != missing),
    ])
    candidate = Opportunity(
        source='github_bounty', external_id='12', kind='bounty', title='Fix Python CSV export',
        url=url, created_at=now, verified_at=now,
        raw_json=json.dumps({'state': 'open', 'html_url': url, 'body': body, 'gitpay': {
            'id': 12, 'reward_usd': 9.2, 'payout_ready': True,
            'open_pr_count': 0, 'verified_at': now,
        }}),
    )
    result = qualify(extract_evidence(candidate), FiltersConfig())
    assert result.category == 'review_needed'
    assert reason in result.classification_reasons


def test_alert_recheck_stops_gitpay_batch_on_rate_limit(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    candidates = []
    for number in (12, 13):
        url = f'https://github.com/example/project/issues/{number}'
        candidates.append(Opportunity(
            source='github_bounty', external_id=str(number), kind='bounty',
            title='Fix Python CSV export', url=url, created_at=now, verified_at=now,
            raw_json=json.dumps({
                'state': 'open', 'html_url': url,
                'body': 'Fix the Python CSV exporter for UTF-8 filenames.\nNo upfront costs.\n'
                        'Deliverable: corrected exporter\nAcceptance criteria: Unicode tests pass\nSubmission: open a PR',
                'gitpay': {'id': number, 'reward_usd': 9.2, 'payout_ready': True,
                           'open_pr_count': 0, 'verified_at': now},
            }),
        ))

    monkeypatch.setattr(GitpayHunter, 'fetch', lambda self: candidates)
    rechecks = []

    def rate_limited(opp, **kwargs):
        rechecks.append(opp.external_id)
        raise GitHubVerificationError('Unable to verify current Gitpay payout (Retry-After: 60)', status_code=429)

    monkeypatch.setattr('earn_radar.cli.refresh_github_opportunity', rate_limited)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'sources': {
        'github_bounty': {'enabled': False}, 'remote_job': {'enabled': False},
        'gitpay': {'enabled': True, 'payout_ready': True},
    }}), encoding='utf-8')
    db_path = tmp_path / 'scan.db'
    result = CliRunner().invoke(app, ['scan', '--config', str(config), '--db', str(db_path)])
    assert result.exit_code == 0, result.output
    assert len(rechecks) == 1
    assert 'Retry-After: 60' in result.output
    assert not Database(db_path).list_opportunities(category='action_now')
