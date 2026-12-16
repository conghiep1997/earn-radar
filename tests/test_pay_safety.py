"""Regression coverage for pay and candidate-cost review findings."""

import json
from datetime import datetime, timezone

import pytest

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.hunters.remote_job_hunter import parse_hourly_usd
from earn_radar.qualification import extract_evidence, qualify


def listing(pay, *, kind='job', fees='No upfront costs.', salary=None):
    url = 'https://github.com/example/python/issues/1'
    body = f'{pay}\nDeliverable: Fix Python\nAcceptance: Tests pass\nSubmission: PR\nNo application. No interview. Start tasks immediately.\n{fees}'
    payload = {'state': 'open', 'html_url': url, 'body': body}
    if salary is not None:
        payload['salary'] = salary
    return Opportunity(source='github_bounty', external_id='1', kind=kind,
                       title='Python work', url=url, created_at='',
                       verified_at=datetime.now(timezone.utc).isoformat(),
                       raw_json=json.dumps(payload))


@pytest.mark.parametrize('pay', [
    'Rate: up to $100/hour',
    'Rate: $50/hour\nContest: only the winner is paid',
    'Rate: $25/hour paid in ETH',
    'We spend $15/hour on cloud credits.',
    'Hiring Python developers. We spend $15/hour on cloud credits.',
    'Rate: NZD $20/hour',
    'Rate: $10/hour (estimated)',
    'Rate: $20/hour in points',
    'Rate: $9/hour, payment in DOGE',
    'Rate: $20/hour in sats',
    'Rate: $20/hour in XRP',
])
@pytest.mark.parametrize('structured', [False, True])
def test_uncertain_unrelated_or_token_pay_cannot_be_confirmed_as_usd(pay, structured):
    opp = listing(pay, salary='$25/hour' if structured else None)
    # A genuine structured USD salary may coexist with unrelated expense prose.
    if structured and 'We spend' in pay:
        assert extract_evidence(opp).hourly_usd == 25
        return
    result = qualify(extract_evidence(opp), FiltersConfig())
    assert result.reward_confirmed is False
    assert result.category != 'action_now'


@pytest.mark.parametrize('pay', [
    'EUR 10-30/hour', 'CAD $6-$10/hour', '20-30/hour', '$0-$20/hour', '$20-$10/hour',
    'CHF $20/hour', 'DOGE $9/hour',
    'Pay: $250',
    '$40-$50/hour, training $2/hour', '$0/hour or $6/hour',
    '$9/hour, no payment is guaranteed', '$9/hour, only top 5 paid',
])
def test_invalid_or_non_usd_ranges_are_not_hourly_usd(pay):
    assert parse_hourly_usd(pay) is None
    result = qualify(extract_evidence(listing('', salary=pay)), FiltersConfig())
    assert result.category != 'action_now'
    assert result.hourly_usd is None


@pytest.mark.parametrize('fee', [
    'Participants are responsible for network fees.',
    'Applicants cover all transaction fees before submitting.',
    'You pay API fees before starting.',
    'Pay transaction fees to participate.',
    'Network fees are required to participate.',
    'Network fees paid by participants.',
])
@pytest.mark.parametrize('kind', ['bounty', 'job'])
def test_participant_costs_override_no_upfront_boilerplate(fee, kind):
    pay = 'Reward: $20' if kind == 'bounty' else 'Rate: $20/hour'
    result = qualify(extract_evidence(listing(pay, kind=kind, fees=f'No upfront costs. {fee}')), FiltersConfig())
    assert result.upfront_cost is not False
    assert result.category != 'action_now'


def test_no_guaranteed_payment_is_not_a_fee_waiver():
    result = qualify(extract_evidence(listing('Reward: $20', kind='bounty', fees='No payment is guaranteed.')), FiltersConfig())
    assert result.upfront_cost is None
    assert result.category != 'action_now'


@pytest.mark.parametrize('fees', ['No training fees.', 'No equipment fees.'])
def test_waiver_of_a_specific_fee_does_not_prove_all_upfront_costs_are_waived(fees):
    result = qualify(extract_evidence(listing('Reward: $20', kind='bounty', fees=fees)), FiltersConfig())

    assert result.upfront_cost is None
    assert result.category == 'review_needed'


def test_unguaranteed_bounty_is_blocked_even_with_explicit_fee_waiver():
    result = qualify(extract_evidence(listing('Reward: $20\nNo payment is guaranteed.', kind='bounty')), FiltersConfig())
    assert result.reward_confirmed is False
    assert result.category != 'action_now'


@pytest.mark.parametrize('markup', [
    '<p>Rate: $4 &ndash; $40/hour</p>',
    '<p>Rate: <b>$4</b> - <b>$40/hour</b></p>',
    '<p>Rate: <b>$4 - $40</b>/hour</p>',
    'Rate: 4 - 40 USD/ hour',
    'Rate: 4 - USD 40/ hour',
])
@pytest.mark.parametrize(('minimum', 'expected'), [(0, 'action_now'), (5, 'review_needed')])
def test_html_preserves_hourly_floor_and_only_applies_explicit_minimum(markup, minimum, expected):
    result = qualify(extract_evidence(listing(markup)), FiltersConfig(min_hourly_usd=minimum))
    assert result.hourly_usd == 4
    assert result.category == expected


def test_negative_amount_with_usd_suffix_is_not_hourly_pay():
    assert parse_hourly_usd('Rate: -8 USD/hour') is None


def test_confirmed_hourly_range_still_qualifies():
    result = qualify(extract_evidence(listing('Rate: $14-$20/hour')), FiltersConfig())
    assert result.hourly_usd == 14
    assert result.category == 'action_now'


def test_usd_marker_after_lower_range_amount_keeps_floor():
    assert parse_hourly_usd('Rate: $4 USD - $40/hour') == 4


@pytest.mark.parametrize('salary', ['$4 &ndash; $40/hour', 'Rate: $4−$20/hour'])
@pytest.mark.parametrize(('minimum', 'expected'), [(0, 'action_now'), (5, 'review_needed')])
def test_encoded_or_unicode_salary_preserves_floor(salary, minimum, expected):
    result = qualify(extract_evidence(listing('', salary=salary)), FiltersConfig(min_hourly_usd=minimum))
    assert result.hourly_usd == 4
    assert result.category == expected


def test_hosting_expense_is_not_worker_compensation():
    result = qualify(extract_evidence(listing('We pay $15/hour for hosting.')), FiltersConfig())
    assert result.reward_confirmed is False
    assert result.category != 'action_now'
