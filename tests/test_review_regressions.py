import json
from datetime import datetime, timezone
import pytest
from earn_radar.config import FiltersConfig, load_config
from earn_radar.hunters.base import Opportunity
from earn_radar.qualification import extract_evidence, qualify
from earn_radar.db import Database

BASE = "Deliverable: Python fix\nAcceptance: Tests pass\nSubmission: PR\nNo application required. No interview. No upfront costs."
def make(body, ext="1", url="https://github.com/a/b/issues/1"):
    return qualify(extract_evidence(Opportunity(source="github", external_id=ext, kind="bounty", title="Python fix", url=url, created_at=datetime.now(timezone.utc).isoformat(), raw_json=json.dumps({"state":"open", "html_url":url, "body":body+"\n"+BASE}), verified_at=datetime.now(timezone.utc).isoformat())), FiltersConfig())

@pytest.mark.parametrize("body", ["Contest, only winner gets paid\nRate: $10/hr", "Bounty: $10\nParticipation costs 20 USDC.", "Reward: $20/month", "The payment processing bug occurs for $10", "Reward: $30 in ETH", "Bounty: $0 to $25", "Reward: 0–20 USDC", "Reward: $25\nOnly the best submission gets paid.", "Reward: $25\nBuy API credits before starting. No fees."])
def test_unsafe_terms_not_actionable(body):
    assert make(body).category != "action_now"

@pytest.mark.parametrize("body", ["Reward: $10 per hour", "Rate: $10/hr", "Bounty: $10k"])
def test_valid_payment(body):
    assert make(body).category == "action_now"


@pytest.mark.parametrize(('stack', 'reward', 'expected'), [
    ('full-stack', '1', 'action_now'), ('Next.js', '1', 'action_now'), ('Node.js', '1', 'action_now'),
    ('React', '0.99', 'action_now'), ('Fortran', '1', 'action_now'),
    ('Translation', '0.01', 'action_now'), ('Graphic design', '0.5', 'action_now'),
])
def test_configured_bounty_has_no_skill_or_positive_pay_restriction(stack, reward, expected):
    now = datetime.now(timezone.utc).isoformat()
    url = 'https://github.com/example/app/issues/1'
    body = f'Tech stack: {stack}\nReward: ${reward}\nNo upfront costs.\nFix the export flow and add a regression test.'
    opportunity = Opportunity(
        source='github_bounty', external_id='1', kind='bounty', title='Fix export flow',
        url=url, created_at=now, verified_at=now,
        raw_json=json.dumps({'state': 'open', 'html_url': url, 'body': body}),
    )
    assert qualify(extract_evidence(opportunity), load_config('config.yaml').filters).category == expected


def test_github_bounty_uses_stack_from_issue_body_with_explicit_no_fee_evidence():
    url = "https://github.com/acme/service/issues/7"
    body = """## Task\nFix the Python webhook retry behavior when the upstream returns HTTP 429.\n\nAdd a regression test for retry limits and document the configuration.\nNo upfront fees."""
    opp = Opportunity(
        source="github_bounty", external_id="natural-issue", kind="bounty",
        title="Fix webhook retry behavior", url=url, repo_or_company="acme/service",
        created_at=datetime.now(timezone.utc).isoformat(),
        raw_json=json.dumps({"state": "open", "html_url": url,
                             "body": "Reward: $25\n" + body}),
        verified_at=datetime.now(timezone.utc).isoformat(),
    )

    result = qualify(extract_evidence(opp), FiltersConfig())

    assert result.category == "action_now"
    assert result.upfront_cost is False


def test_raw_github_task_with_unknown_upfront_cost_remains_review_needed():
    url = "https://github.com/acme/service/issues/10"
    body = "Reward: $25\nFix the Python webhook retry behavior and add a regression test for retries."
    opp = Opportunity(source="github_bounty", external_id="unknown-cost", kind="bounty",
        title="Webhook retry fix", url=url, repo_or_company="acme/service",
        created_at=datetime.now(timezone.utc).isoformat(),
        raw_json=json.dumps({"state": "open", "html_url": url, "body": body}),
        verified_at=datetime.now(timezone.utc).isoformat())

    result = qualify(extract_evidence(opp), FiltersConfig())

    assert result.category == "review_needed"
    assert "Upfront cost present or unknown" in result.classification_reasons


def test_github_bounty_with_only_reward_line_has_no_actionable_scope():
    url = "https://github.com/acme/service/issues/8"
    opp = Opportunity(source="github_bounty", external_id="empty-scope", kind="bounty",
        title="Python bounty", url=url, repo_or_company="acme/service",
        created_at=datetime.now(timezone.utc).isoformat(),
        raw_json=json.dumps({"state": "open", "html_url": url, "body": "Reward: $10"}),
        verified_at=datetime.now(timezone.utc).isoformat())
    result = qualify(extract_evidence(opp), FiltersConfig())
    assert result.category == "review_needed"
    assert "Task description missing" in result.classification_reasons


@pytest.mark.parametrize("body", [
    "Reward: $25\nThe fix requires purchasing a paid API subscription.",
    "Reward: $25\nAcceptance requires a real paid gateway call.",
    "Reward: $25\nYou must fund the transaction and pay gas before submission.",
])
def test_github_bounty_with_explicit_required_spend_stays_blocked(body):
    result = make(body)
    assert result.category != "action_now"


@pytest.mark.parametrize("title, body", [
    ("Python retry task", "Reward: $25\nDo not use Python. Implement the retry handler in Rust and add a reproducible integration test."),
    ("Python retry task", "Reward: $25\nImplement the retry handler in Rust. Python is not allowed. Submit a pull request with passing tests. No fees."),
    ("Python retry task", "Reward: $25\nTech stack: Rust. Port the existing Python library to Rust and submit a PR. No fees."),
    ("Data storage task", "Reward: $25\nImplement the storage layer using NoSQL and add a reproducible integration test."),
    ("Python retry task", "Reward: $25\nFix the retry handler and add an integration test. A paid account is required for testing."),
    ("Python retry task", "Reward: $25\nFix the retry handler and add an integration test. You need to pay $15 before starting work."),
    ("Python retry task", "Reward: $25\nFix the retry handler and add an integration test. To start, pay $10 to unlock the sandbox."),
    ("Python retry task", "Reward: $25\nFix the retry handler and add an integration test. Contributors cover a mandatory $12 charge before testing."),
    ("Python retry task", "Reward: $25\nFix the retry handler and add an integration test. This task is already claimed."),
    ("Python retry task", "Reward: $25\nFix the retry handler and add an integration test. Please do not submit pull requests; this is reserved for our internal team."),
    ("Python retry task", "Reward: $25\nMore details will be announced later. This is a placeholder only."),
])
def test_raw_github_issues_do_not_promote_conflicting_or_blocked_tasks(title, body):
    url = "https://github.com/acme/service/issues/9"
    opp = Opportunity(source="github_bounty", external_id="raw-issue", kind="bounty",
        title=title, url=url, repo_or_company="acme/service",
        created_at=datetime.now(timezone.utc).isoformat(),
        raw_json=json.dumps({"state": "open", "html_url": url, "body": body}),
        verified_at=datetime.now(timezone.utc).isoformat())

    result = qualify(extract_evidence(opp), FiltersConfig(target_stacks=['python', 'nodejs', 'sql', 'docker']))

    assert result.category == "review_needed"


def test_bounty_does_not_require_job_application_or_interview_fields():
    assert make("Reward: $10").category == "action_now"


def test_missing_payout_does_not_claim_currency_needs_token_verification():
    assert 'Currency requires token verification' not in make('No reward mentioned').classification_reasons


@pytest.mark.parametrize("body", [
    "Reward: $5 USDC", "Reward: $10 paid in USDT", "Reward: $5 in USDC",
    "Reward: $5 usdc", "Reward: $5 (USDC)", "Bounty $5 usdt",
    "Rate: $5 (USDC)", "Reward: $5 in usdc", "Reward: $5\nPayment: USDT",
    "Reward: $5\n**Payment:** USDT", "Reward: $5\nPayment: USDT on Solana",
])
def test_dollar_prefixed_stablecoin_still_requires_market_verification(body):
    result = make(body)
    assert result.payout_type == 'token'
    assert result.reward_usd is None
    assert result.category == 'review_needed'


def test_paid_issue_label_is_not_an_open_bounty_candidate():
    opp = Opportunity(source="github", external_id="paid", kind="bounty", title="Python webhook fix",
        url="https://github.com/a/b/issues/2", created_at=datetime.now(timezone.utc).isoformat(), raw_json=json.dumps({
        "state": "open", "labels": [{"name": "PAID"}],
        "body": "Reward: $50\nNo upfront fees.",
    }))
    result = qualify(extract_evidence(opp), FiltersConfig())
    assert result.category == 'closed_or_expired'
    assert result.classification_reasons == ['Source marks this bounty paid']


def test_stablecoin_mention_in_task_description_is_not_payout_currency():
    result = make("Reward: $10 for a Python USDC tracker")
    assert result.currency == 'USD'
    assert result.payout_type == 'fixed'


def test_non_usd_token_in_line_is_not_a_usd_payout():
    assert make("Reward: $5 in doge").category == 'review_needed'

def test_mirror_first(tmp_path):
    db=Database(tmp_path/"x.db");db.migrate()
    original=make("Bounty: $10", "original")
    mirror=original.model_copy(deep=True);mirror.external_id="mirror";mirror.raw_json=json.dumps({"html_url":"https://github.com/mirror/tasks/issues/3"});mirror.category="review_needed";mirror.duplicate_of=original.url
    db.upsert_opportunities([mirror,original])
    assert [x.external_id for x in db.get_unnotified_opportunities()] == ["original"]
    db.upsert_opportunities([mirror,original])
    assert [x.external_id for x in db.get_unnotified_opportunities()] == ["original"]


def test_github_identity_replaces_legacy_opire_primary(tmp_path):
    db = Database(tmp_path / "source-switch.db")
    db.migrate()
    legacy = make("Reward: $4")
    legacy.source = "opire_board"
    legacy.external_id = legacy.url
    db.upsert_opportunities([legacy])

    refreshed = make("Reward: $10")
    refreshed.source = "github_bounty"
    refreshed.external_id = "42"
    db.upsert_opportunities([refreshed])
    rows = db.list_opportunities(category="all")
    assert next(row for row in rows if row.source == "github_bounty").category == "action_now"
    assert next(row for row in rows if row.source == "opire_board").category == "review_needed"
    assert [(row.source, row.external_id) for row in db.get_unnotified_opportunities()] == [
        ("github_bounty", "42")
    ]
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
