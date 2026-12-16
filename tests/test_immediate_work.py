"""User requirements: any skill, positive pay, verified immediate access."""
from datetime import datetime, timedelta, timezone
import json

import pytest
import httpx

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.qualification import extract_evidence, qualify
from earn_radar.scan_report import write_scan_report
from earn_radar.hunters.github_bounty_hunter import refresh_github_opportunity, GitHubVerificationError


def job(terms):
    now = datetime.now(timezone.utc)
    body = (
        'Rate: $0.10/hour\nDeliverable: Translate a short text\n'
        'Acceptance: Accurate translation\nSubmission: Task dashboard\n'
        f'No upfront costs.\nDeadline: {(now + timedelta(days=1)).isoformat()}\n' + terms
    )
    return Opportunity(
        source='task_board', external_id='translation', kind='job', title='Translate text',
        url='https://example.com/tasks/translation', created_at=now.isoformat(),
        verified_at=now.isoformat(), deadline=(now + timedelta(days=1)).isoformat(),
        raw_json=json.dumps({'state': 'open', 'description': body}),
    )


@pytest.mark.parametrize('wording', ['No interview.', 'Without an interview.', 'Interview-free.'])
def test_self_service_registration_can_start_now(wording):
    result = qualify(extract_evidence(job('Register and start tasks immediately. ' + wording)), FiltersConfig())
    assert result.requires_application is False
    assert result.requires_interview is False
    assert result.hourly_usd == .1
    assert result.category == 'action_now'


@pytest.mark.parametrize('blocker', [
    'Wait for approval.', 'If selected, you can start.', 'Join the waitlist.',
    'Complete the assessment before working.', 'Video interview required.',
    'Approval is required before you can work.', 'You must be approved first.',
    'A qualification test is required.',
    'Approval required.', 'Start work immediately after passing the test.',
    'After being selected you can work.', 'You cannot start work immediately.',
])
def test_signup_copy_cannot_override_selection_or_interview(blocker):
    terms = f'Register and start tasks immediately. No interview. {blocker}'
    assert qualify(extract_evidence(job(terms)), FiltersConfig()).category == 'hidden_application'


def test_no_interview_alone_does_not_prove_immediate_access():
    assert qualify(extract_evidence(job('No interview.')), FiltersConfig()).category == 'hidden_application'


def test_self_service_alone_does_not_prove_no_interview():
    assert qualify(extract_evidence(job('Register and start tasks immediately.')), FiltersConfig()).category == 'hidden_application'


@pytest.mark.parametrize('terms', [
    'No CV required. No interview.',
    'Register and start the application immediately. No interview.',
    'No application required. No interview.',
])
def test_application_access_is_not_work_access(terms):
    result = qualify(extract_evidence(job(terms)), FiltersConfig())
    assert result.category == 'hidden_application'
    assert 'Immediate task access unverified' in result.classification_reasons


def test_activation_fee_overrides_free_signup_copy():
    result = qualify(extract_evidence(job(
        'Register and start tasks immediately. No interview. A $15 activation fee is required.'
    )), FiltersConfig())
    assert result.upfront_cost is True
    assert result.category != 'action_now'


def test_explicit_tech_filter_remains_available():
    candidate = extract_evidence(job('Register and start tasks immediately. No interview.'))
    result = qualify(candidate, FiltersConfig(target_stacks=['fortran']))
    assert result.category == 'review_needed'
    assert 'No matching target stack' in result.classification_reasons


def test_report_exposes_screening_coverage_and_reasons(tmp_path):
    candidate = qualify(extract_evidence(job('No interview. Wait for approval.')), FiltersConfig())
    report = write_scan_report(tmp_path / 'report.json', [candidate])
    row = report['candidates'][0]
    assert row['requires_interview'] is False
    assert row['requires_application'] is True
    assert row['verified_at'] and row['deadline']
    assert report['coverage']['by_source'] == {'task_board': 1}
    assert report['coverage']['by_category'] == {'hidden_application': 1}
    assert report['coverage']['blockers']['Recruitment/application/interview workflow'] == 1


def test_report_shows_failed_sources_even_without_candidates(tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_TOKEN', 'private-test-token')
    report = write_scan_report(tmp_path / 'report.json', [], enabled_sources=['github_bounty'],
                               source_errors=['HTTP 403 private-test-token'])
    assert report['coverage']['enabled_sources'] == ['github_bounty']
    assert report['coverage']['source_errors'] == ['HTTP 403 [redacted]']


def test_report_unchanged_ignores_verification_clock_and_success_is_not_blocker(tmp_path):
    path = tmp_path / 'report.json'
    candidate = qualify(extract_evidence(job('Start tasks immediately. No interview.')), FiltersConfig())
    write_scan_report(path, [candidate])
    candidate.verified_at = datetime.now(timezone.utc).isoformat()
    report = write_scan_report(path, [candidate])
    assert report['unchanged'] == 1
    assert report['coverage']['blockers'] == {}


@pytest.mark.parametrize('events,headers,blocked', [
    ([], {}, False),
    ([{'event': 'cross-referenced', 'source': {'issue': {'state': 'open', 'html_url': 'https://github.com/a/b/issues/2'}}}], {}, False),
    ([{'event': 'cross-referenced', 'source': {'issue': {'state': 'closed', 'pull_request': {}, 'html_url': 'https://github.com/a/b/pull/3'}}}], {}, False),
    ([{'event': 'cross-referenced', 'source': {'issue': {'state': 'open', 'pull_request': {'url': 'https://api.github.com/repos/a/b/pulls/3'}, 'html_url': 'https://github.com/a/b/pull/3'}}}], {}, True),
    ([{'event': 'commented', 'body': '/claim'}], {}, True),
    ([{'event': 'connected'}], {}, True),
    ([], {'Link': '<https://api.github.com/repos/a/b/issues/1/timeline?page=2>; rel="next"'}, True),
    ({'bad': 'response'}, {}, True),
])
def test_github_availability_requires_verified_claims_and_pr_scope(events, headers, blocked):
    candidate = job('No interview.')
    candidate.url = 'https://github.com/a/b/issues/1'
    candidate.kind = 'bounty'

    def handler(request):
        if request.url.path.endswith('/timeline'):
            return httpx.Response(200, json=events, headers=headers)
        return httpx.Response(200, json={'state': 'open', 'title': 'Translate guide',
            'body': 'Reward: $0.10\nTranslate the full guide from English into Vietnamese. No upfront costs.',
            'html_url': candidate.url, 'labels': []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        if blocked:
            with pytest.raises(GitHubVerificationError):
                refresh_github_opportunity(candidate, client, check_availability=True)
        else:
            result = refresh_github_opportunity(candidate, client, check_availability=True)
            assert qualify(result, FiltersConfig()).category == 'action_now'


def test_nonfinite_payout_cannot_be_actionable():
    candidate = extract_evidence(job('Start tasks immediately. No interview.'))
    candidate.reward_amount = candidate.hourly_usd = float('inf')
    assert qualify(candidate, FiltersConfig()).category != 'action_now'
