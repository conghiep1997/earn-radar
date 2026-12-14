import json
from datetime import datetime, timezone
import pytest
from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.qualification import extract_evidence, qualify
from earn_radar.db import Database

BASE = "Deliverable: Python fix\nAcceptance: Tests pass\nSubmission: PR\nNo application required. No interview. No upfront costs."
def make(body, ext="1", url="https://github.com/a/b/issues/1"):
    return qualify(extract_evidence(Opportunity(source="github", external_id=ext, kind="bounty", title="Python fix", url=url, created_at=datetime.now(timezone.utc).isoformat(), raw_json=json.dumps({"state":"open", "html_url":url, "body":body+"\n"+BASE}), verified_at=datetime.now(timezone.utc).isoformat())), FiltersConfig())

@pytest.mark.parametrize("body", ["Contest, only winner gets paid\nRate: $10/hr", "Bounty: $10\nParticipation costs 20 USDC.", "Reward: $20/month", "The payment processing bug occurs for $10", "Reward: $30 in ETH", "Bounty: $0 to $25", "Reward: 0–20 USDC", "Reward: $25\nOnly the best submission gets paid.", "Reward: $25\nBuy API credits before starting. No fees."])
def test_unsafe_terms_not_actionable(body):
    assert make(body).category != "action_now"

@pytest.mark.parametrize("body", ["Reward: $10 per hour", "Rate: $10/hr", "Bounty: $10k", "Reward: 10 USDC\nNo deposit. No entry fee."])
def test_valid_payment(body):
    assert make(body).category == "action_now"

def test_mirror_first(tmp_path):
    db=Database(tmp_path/"x.db");db.migrate()
    original=make("Bounty: $10", "original")
    mirror=original.model_copy(deep=True);mirror.external_id="mirror";mirror.raw_json=json.dumps({"html_url":"https://github.com/mirror/tasks/issues/3"});mirror.category="review_needed";mirror.duplicate_of=original.url
    db.upsert_opportunities([mirror,original])
    assert [x.external_id for x in db.get_unnotified_opportunities()] == ["original"]
    db.upsert_opportunities([mirror,original])
    assert [x.external_id for x in db.get_unnotified_opportunities()] == ["original"]

@pytest.mark.parametrize("body", ["Reward: $10\nUpfront fee: $5", "Reward: $10\nPay a $20 application fee before starting.", "Reward: $10 in DOGE", "Reward: $10/year", "Reward: $10 for winning entry only", "Reward: $10\nYou must apply first."])
def test_release_audit_blocks_unsafe_offers(body):
    assert make(body).category != 'action_now'

@pytest.mark.parametrize('body', ['Reward: $10\nEntry cost: $5', 'Reward: $10\nUpfront payment: $5', 'Reward: $10\nRegistration costs 10 USDC.', 'Reward: $10 DOGE'])
def test_release_audit_cost_and_currency_variants(body):
    assert make(body).category != 'action_now'

def test_legacy_notified_url_backfilled(tmp_path):
    import sqlite3
    from earn_radar.db import MIGRATIONS
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT)')
        for version, name, statements in MIGRATIONS:
            if version > 3:
                continue
            for statement in statements:
                conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES (?, ?)', (version, name))
        conn.execute("INSERT INTO opportunities(source,external_id,kind,title,url,created_at,notified_at) VALUES ('mirror','old','bounty','Python','https://github.com/A/B/issues/1/?old#anchor','2026-12-14','2026-12-14')")
    db = Database(path)
    db.migrate()
    original = make('Reward: $10', 'original')
    db.upsert_opportunities([original])
    assert db.get_unnotified_opportunities() == []
