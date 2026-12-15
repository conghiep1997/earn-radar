import json

from earn_radar.hunters.base import Opportunity
from earn_radar.scan_report import write_scan_report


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
