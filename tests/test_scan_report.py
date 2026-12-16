import json

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.scan_report import hourly_job_leads, research_leads, write_scan_report


def test_report_preserves_rejections_and_compares_changes(tmp_path):
    path = tmp_path / 'scan.json'
    opp = Opportunity(source='github_bounty', external_id='1', kind='bounty',
                      title='Fix Python tests', url='https://github.com/a/b/issues/1',
                      created_at='', reward_usd=25, reward_confirmed=True,
                      source_state='open', classification_reasons=['Upfront cost present or unknown'])
    first = write_scan_report(path, [opp])
    assert first['new_or_changed'] == 1
    assert first['candidates'][0]['research_lead'] is True
    assert first['candidates'][0]['category'] == 'review_needed'
    assert write_scan_report(path, [opp])['unchanged'] == 1
    opp.upfront_cost = True
    third = write_scan_report(path, [opp])
    assert third['candidates'][0]['research_lead'] is False
    assert json.loads(path.read_text())['new_or_changed'] == 1


def test_claimed_and_unpaid_are_not_research_leads(tmp_path):
    opp = Opportunity(source='github_bounty', external_id='1', kind='bounty',
                      title='Python fix', url='https://github.com/a/b/issues/1', created_at='')
    assert not write_scan_report(tmp_path / 'scan.json', [opp])['candidates'][0]['research_lead']
    opp.reward_confirmed, opp.reward_usd, opp.source_state = True, 50, 'open'
    opp.classification_reasons = ['Issue is claimed, reserved, or lacks published task details']
    assert not write_scan_report(tmp_path / 'scan.json', [opp])['candidates'][0]['research_lead']


def test_below_threshold_and_unverified_tokens_are_not_paid_leads(tmp_path):
    opp = Opportunity(source='github_bounty', external_id='1', kind='bounty',
                      title='Python fix', url='https://github.com/a/b/issues/1', created_at='',
                      reward_confirmed=True, reward_usd=0.5, source_state='open',
                      classification_reasons=['Missing payout or below minimum'])
    assert not write_scan_report(tmp_path / 'scan.json', [opp])['candidates'][0]['research_lead']
    opp.reward_usd = 25
    opp.classification_reasons = ['Token identity, current USD quote or liquidity unverified']
    assert not write_scan_report(tmp_path / 'scan.json', [opp])['candidates'][0]['research_lead']


def test_verified_action_does_not_count_as_research_lead(tmp_path):
    opp = Opportunity(source='github_bounty', external_id='1', kind='bounty', title='Python fix',
                      url='https://github.com/a/b/issues/1', created_at='', reward_usd=20,
                      reward_confirmed=True, source_state='open', upfront_cost=False, category='action_now')
    report = write_scan_report(tmp_path / 'scan.json', [opp])
    assert not report['candidates'][0]['research_lead']


def test_display_deduplicates_github_and_devpool_review_leads():
    github = {'source': 'github_bounty', 'url': 'https://github.com/acme/tools/issues/1',
              'category': 'review_needed', 'research_lead': True}
    devpool = {**github, 'source': 'devpool', 'url': 'https://github.com/Acme/Tools/issues/1/'}
    assert research_leads([github, devpool]) == [github]
    ready = {**github, 'category': 'action_now', 'research_lead': False}
    assert research_leads([devpool, ready]) == []


def test_hourly_job_leads_only_include_unresolved_jobs_at_the_configured_floor():
    def job(title, *, rate=25, confirmed=True, cost=None, category='hidden_application'):
        return Opportunity(
            source='weworkremotely', external_id=title, kind='job', title=title,
            url=f'https://example.com/{title.replace(" ", "-")}', repo_or_company='Example',
            created_at='', hourly_usd=rate, reward_amount=rate, currency='USD',
            payout_type='hourly', reward_confirmed=confirmed, upfront_cost=cost,
            category=category, raw_json='{}',
        )

    candidates = [
        job('Python contractor', cost=None),
        job('Python writer', cost=True),
        job('Python marketer', confirmed=False),
        job('Python analyst', rate=4.99),
        job('Unrelated designer'),
        job('Closed Python role', category='closed_or_expired'),
        job('Nonfinite Python role', rate=float('inf')),
    ]
    leads = hourly_job_leads(candidates, FiltersConfig(target_stacks=['python'], min_hourly_usd=5))
    assert leads == [candidates[0], candidates[4]]


def test_scan_report_legacy_rows_remain_unchanged_after_kind_field_addition(tmp_path):
    path = tmp_path / 'scan.json'
    opp = Opportunity(source='remoteok', external_id='1', kind='job', title='Python role',
                      url='https://example.com/jobs/1', created_at='', hourly_usd=25,
                      reward_amount=25, currency='USD', payout_type='hourly', reward_confirmed=True)
    first = write_scan_report(path, [opp])
    rows = first['candidates']
    rows[0].pop('kind', None)
    path.write_text(json.dumps(first), encoding='utf-8')
    assert write_scan_report(path, [opp])['unchanged'] == 1
