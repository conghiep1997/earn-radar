"""Unit tests for Typer CLI commands (scan & list)."""

from pathlib import Path
from datetime import datetime, timezone
import json

import httpx
import pytest
from typer.testing import CliRunner

from earn_radar.cli import app
from earn_radar.db import Database
from earn_radar.hunters.base import Opportunity
from earn_radar.hunters.github_bounty_hunter import GitHubVerificationError
from earn_radar.hunters.remote_job_hunter import RemoteJobHunter

runner = CliRunner()


def actionable(opp: Opportunity) -> Opportunity:
    opp.raw_json = json.dumps({
        "state": "open",
        "body": f"Bounty: ${opp.reward_usd}\nDeliverable: Fix Python bug\nAcceptance: Tests pass and maintainer accepts\nSubmission: Submit pull request\nNo application required. No interview. No upfront costs.",
    })
    opp.verified_at = datetime.now(timezone.utc).isoformat()
    return opp


def mock_refresh(opp: Opportunity, **kwargs) -> Opportunity:
    opp.source_state = "open"
    opp.verified_at = datetime.now(timezone.utc).isoformat()
    return opp


def test_funded_command_shows_pool_without_confirmed_payout(monkeypatch) -> None:
    candidate = Opportunity(
        source='github_bounty', external_id='101', kind='bounty', title='Fix frontend export',
        url='https://github.com/acme/app/issues/1', created_at='', funding_pool_usd=42,
    )
    monkeypatch.setattr('earn_radar.cli.IssueHuntHunter.fetch_funded_candidates', lambda self: [candidate])
    result = runner.invoke(app, ['funded'])
    assert result.exit_code == 0, result.output
    assert 'Pool $42.00' in result.output and candidate.url in result.output


def test_devpool_scan_reports_priced_leads_without_persisting_or_alerting(tmp_path, monkeypatch) -> None:
    from earn_radar.hunters.devpool_hunter import DevPoolHunter

    url = 'https://github.com/acme/python/issues/1'

    def handler(request):
        if request.url.host == 'raw.githubusercontent.com':
            return httpx.Response(200, json=[{
                'url': url, 'title': 'Fix the Python parser',
                'body': 'Fix the Python parser for quoted fields and add regression tests.',
                'state': 'open', 'assignees': [], 'labels': ['Price: 100 USD'],
                'updated_at': '2026-12-01T00:00:00Z',
            }])
        if request.url.path.endswith('/comments'):
            return httpx.Response(200, json=[])
        assert request.url.path == '/repos/acme/python/issues/1'
        return httpx.Response(200, json={
            'state': 'open', 'id': 1, 'title': 'Fix the Python parser', 'assignees': [],
            'body': 'Fix the Python parser for quoted fields and add regression tests. No upfront costs.',
            'labels': [{'name': 'Price: 100 USD'}],
        })

    def notify(self, opportunities):
        assert opportunities == []
        return 0

    config = tmp_path / 'scan.yaml'
    config.write_text('sources:\n  devpool: {enabled: true}\n  github_bounty: {enabled: false}\n'
                      '  remote_job: {enabled: false}\n', encoding='utf-8')
    db = tmp_path / 'scan.db'
    report = tmp_path / 'scan.json'
    monkeypatch.setattr('earn_radar.cli.Notifier.notify', notify)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr('earn_radar.cli.DevPoolHunter', lambda **kwargs: DevPoolHunter(**kwargs, client=client))
        result = runner.invoke(app, ['scan', '--config', str(config), '--db', str(db), '--report', str(report)])
    assert result.exit_code == 0, result.output
    assert 'Discovered via devpool: 1 for manual review' in result.output
    assert 'Price: 100 USD' in result.output
    assert 'Alerts: 0' in result.output
    assert Database(db).list_opportunities(category='all') == []
    [row] = json.loads(report.read_text(encoding='utf-8'))['candidates']
    assert row['research_lead'] and row['url'] == url and row['reward_usd'] is None


def test_scan_shows_hourly_job_leads_without_alerting_or_marking_them_actionable(tmp_path, monkeypatch) -> None:
    job = Opportunity(
        source='weworkremotely', external_id='senior-role', kind='job',
        title='Senior Independent Python Software Developer',
        url='https://weworkremotely.com/remote-jobs/senior-role',
        repo_or_company='A.Team', hourly_usd=90,
        created_at='2026-12-16T00:00:00Z',
        raw_json=json.dumps({'description': 'Python backend work. Compensation: $90-$170/hr. Apply now. Interview required.'}),
    )
    config = tmp_path / 'jobs.yaml'
    config.write_text(
        'sources:\n  github_bounty: {enabled: false}\n  remote_job: {enabled: true}\n'
        '  opire_board: {enabled: false}\n  issuehunt: {enabled: false}\n'
        '  superteam_earn: {enabled: false}\n  gitpay: {enabled: false}\n'
        '  devpool: {enabled: false}\nnotifier: {telegram_enabled: false, discord_enabled: false}\n',
        encoding='utf-8',
    )
    db = tmp_path / 'jobs.db'
    report = tmp_path / 'jobs.json'
    monkeypatch.setattr('earn_radar.cli.RemoteJobHunter.fetch', lambda self: [job])
    result = runner.invoke(app, ['scan', '--config', str(config), '--db', str(db), '--report', str(report)])

    assert result.exit_code == 0, result.output
    assert 'Hourly job leads for manual review: 1' in result.output
    assert '$90.00/hr · Senior Independent Python Software Developer · hidden_application' in result.output
    assert 'Recruitment/application/interview workflow' in result.output
    assert 'Alerts: 0' in result.output
    assert Database(db).list_opportunities(category='all') == []
    [row] = json.loads(report.read_text(encoding='utf-8'))['candidates']
    assert row['category'] == 'hidden_application'


def test_scan_finds_jobicy_data_entry_contracts_for_manual_review(tmp_path, monkeypatch) -> None:
    listing = {
        'id': 101, 'jobTitle': 'Spreadsheet cleanup', 'url': 'https://jobicy.com/jobs/101-spreadsheet-cleanup',
        'jobGeo': 'Vietnam', 'jobType': ['Contract'],
        'jobDescription': '<p>Clean up rows in Excel. No application required. No interview. No upfront costs.</p>',
        'salaryCurrency': 'USD', 'salaryPeriod': 'hourly', 'salaryMin': 8, 'salaryMax': 12, 'labels': None,
    }
    requests = []

    def handler(request):
        requests.append(request)
        assert request.url.host == 'jobicy.com' and request.url.path == '/api/jobs'
        assert not {'type', 'geo', 'tag'}.intersection(request.url.params)
        return httpx.Response(200, json={'success': True, 'jobs': [
            None,
            {**listing, 'jobGeo': 'Singapore'},
            {**listing, 'jobType': ['Full-Time']},
            {**listing, 'url': 'https://example.com/fake'},
            {**listing, 'jobTitle': 'Sales Director', 'jobDescription': 'We excel in client relations.'},
            listing,
            {**listing, 'id': 102, 'url': 'https://jobicy.com/jobs/102', 'jobTitle': 'Data entry with fee',
             'jobDescription': 'A $15 training fee is required.'},
            {**listing, 'id': 103, 'url': 'https://jobicy.com/jobs/103', 'jobTitle': 'Expired data entry',
             'expiryDate': '2000-01-01T00:00:00Z'},
            {**listing, 'id': 104, 'url': 'https://jobicy.com/jobs/104', 'jobTitle': 'Data entry with conflicting pay',
             'jobDescription': 'Compensation: $3/hour'},
        ]})

    def notify(self, opportunities):
        assert opportunities == []
        return 0

    config = tmp_path / 'jobs.yaml'
    config.write_text(
        'sources:\n  github_bounty: {enabled: false}\n  remote_job: {providers: [jobicy]}\n',
        encoding='utf-8',
    )
    db = tmp_path / 'jobs.db'
    report = tmp_path / 'jobs.json'
    monkeypatch.setattr('earn_radar.cli.Notifier.notify', notify)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr('earn_radar.cli.RemoteJobHunter', lambda **kwargs: RemoteJobHunter(**kwargs, client=client))
        result = runner.invoke(app, ['scan', '--config', str(config), '--db', str(db), '--report', str(report)])

    assert result.exit_code == 0, result.output
    assert len(requests) == 1
    assert 'Discovered via jobicy: 4' in result.output
    assert 'Hourly job leads for manual review: 1' in result.output
    assert '$8.00/hr · Spreadsheet cleanup · hidden_application' in result.output
    assert 'Jobicy' in result.output
    assert listing['url'] in result.output
    assert 'Data entry with fee' not in result.output
    assert 'Expired data entry' not in result.output
    assert 'Data entry with conflicting pay' not in result.output
    assert 'Alerts: 0' in result.output
    assert Database(db).list_opportunities(category='all') == []
    rows = json.loads(report.read_text(encoding='utf-8'))['candidates']
    assert len(rows) == 4
    assert {row['category'] for row in rows} == {'hidden_application', 'closed_or_expired'}
    row = next(row for row in rows if row['url'] == listing['url'])
    assert row['hourly_usd'] == 8 and json.loads(row['raw_json'])['jobGeo'] == 'Singapore'
    assert any('permission to use AI' in reason for reason in row['reasons'])


def test_cli_scan_and_list(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "cli_test.db"
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("database:\n  path: cli_test.db\n", encoding="utf-8")

    mock_bounty = Opportunity(
        source="github_bounty",
        external_id="b-1",
        kind="bounty",
        title="[bug] Fix Typer CLI",
        url="https://github.com/org/repo/issues/1",
        repo_or_company="org/repo",
        reward_usd=120.0,
        created_at="2026-12-14T00:00:00Z",
    )
    mock_job = Opportunity(
        source="remoteok",
        external_id="j-1",
        kind="job",
        title="Python Automation Engineer",
        url="https://remoteok.com/1",
        repo_or_company="AutoCo",
        hourly_usd=25.0,
        raw_json=json.dumps({"description": "Apply now, interview required"}),
        created_at="2026-12-14T00:00:00Z",
    )

    mock_bounty.title = "[bug] Fix Python Typer CLI"
    actionable(mock_bounty)
    monkeypatch.setattr("earn_radar.cli.refresh_github_opportunity", mock_refresh)
    monkeypatch.setattr("earn_radar.cli.GitHubBountyHunter.fetch", lambda self: [mock_bounty])
    monkeypatch.setattr("earn_radar.cli.RemoteJobHunter.fetch", lambda self: [mock_job])

    res_scan = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res_scan.exit_code == 0
    assert "Eligible: 1 | Filtered: 1 | Removed: 1" in res_scan.output
    assert 'Top rejection reasons (counts may overlap):' in res_scan.output
    assert '1 · Recruitment/application/interview workflow' in res_scan.output

    res_scan2 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res_scan2.exit_code == 0
    assert "Eligible: 1 | Filtered: 1 | Removed: 1" in res_scan2.output

    res_list = runner.invoke(
        app, ["list", "--kind", "bounty", "--limit", "5", "--config", str(cfg_file), "--db", str(db_file)]
    )
    assert res_list.exit_code == 0
    assert "Typer CLI" in res_list.output
    assert "Automation Engineer" not in res_list.output
    hidden = runner.invoke(app, ["list", "--show-hidden", "--config", str(cfg_file), "--db", str(db_file)])
    assert hidden.exit_code == 0, hidden.output
    assert "Typer CLI" in hidden.output
    assert "Automation Engineer" not in hidden.output


def test_cli_missing_explicit_config_exits_nonzero(tmp_path: Path) -> None:
    res = runner.invoke(app, ["scan", "--config", str(tmp_path / "missing.yaml")])
    assert res.exit_code == 1


def test_cli_status_command_updates_and_validates(tmp_path: Path) -> None:
    db_file = tmp_path / "status_cli.db"
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("database:\n  path: status_cli.db\n", encoding="utf-8")

    db = Database(db_file)
    db.migrate()
    db.upsert_opportunities([
        Opportunity(
            source="github_bounty",
            external_id="s-1",
            kind="bounty",
            title="Implement status CLI",
            url="https://github.com/org/repo/issues/10",
            reward_usd=100.0,
            created_at="2026-12-14T00:00:00Z",
        )
    ])

    for status in ("shortlisted", "in_progress", "submitted", "won", "lost", "new"):
        res = runner.invoke(
            app,
            ["status", "1", status, "--config", str(cfg_file), "--db", str(db_file)],
        )
        assert res.exit_code == 0, res.output
        assert status in res.output
        opp = db.get_opportunity(1)
        assert opp is not None
        assert opp.status == status

    res_missing = runner.invoke(
        app,
        ["status", "999", "shortlisted", "--config", str(cfg_file), "--db", str(db_file)],
    )
    assert res_missing.exit_code == 1
    assert "not found" in res_missing.output.lower()

    res_invalid = runner.invoke(
        app,
        ["status", "1", "archived", "--config", str(cfg_file), "--db", str(db_file)],
    )
    assert res_invalid.exit_code != 0


def test_cli_scan_does_not_renotify_on_repeat_runs(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "dedup_cli.db"
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "database:\n"
        f"  path: {db_file.as_posix()}\n"
        "sources:\n"
        "  remote_job:\n"
        "    enabled: false\n"
        "notifier:\n"
        "  telegram_enabled: true\n"
        "  discord_enabled: false\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    sent_texts: list[str] = []
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        sent_texts.append(request.content.decode("utf-8"))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(
        "earn_radar.notifier.dispatcher.httpx.Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )

    high_bounty = Opportunity(
        source="github_bounty",
        external_id="b-high",
        kind="bounty",
        title="Python FastAPI Docker bounty",
        url="https://github.com/org/repo/issues/1",
        repo_or_company="org/repo",
        language="python",
        reward_usd=200.0,
        created_at="2026-12-14T00:00:00Z",
    )
    low_bounty = Opportunity(
        source="github_bounty",
        external_id="b-low",
        kind="bounty",
        title="Tiny $10 typo fix",
        url="https://github.com/org/repo/issues/2",
        repo_or_company="org/repo",
        reward_usd=10.0,
        created_at="2026-12-14T00:00:00Z",
    )

    current_opps = [actionable(high_bounty), low_bounty]
    monkeypatch.setattr("earn_radar.cli.refresh_github_opportunity", mock_refresh)
    monkeypatch.setattr("earn_radar.cli.GitHubBountyHunter.fetch", lambda self: list(current_opps))

    # Run 1: only the bounty with complete evidence qualifies.
    res1 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res1.exit_code == 0, res1.output
    assert "Eligible: 1 | Filtered: 1 | Removed: 1 | Alerts: 1" in res1.output
    assert len(sent_texts) == 1
    assert "Python FastAPI Docker bounty" in sent_texts[0]

    # Run 2 (2 minutes later): same opportunities fetched; must NOT re-notify.
    res2 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res2.exit_code == 0, res2.output
    assert "Eligible: 1 | Filtered: 1 | Removed: 1 | Alerts: 0" in res2.output
    assert len(sent_texts) == 2
    assert json.loads(sent_texts[1])["disable_notification"] is True

    # Run 3: a brand new qualifying opportunity arrives; only the new one is notified.
    new_bounty = Opportunity(
        source="github_bounty",
        external_id="b-new",
        kind="bounty",
        title="New Python SQL bounty",
        url="https://github.com/org/repo/issues/3",
        repo_or_company="org/repo",
        language="python",
        reward_usd=250.0,
        created_at="2026-12-14T00:02:00Z",
    )
    current_opps.append(actionable(new_bounty))
    res3 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res3.exit_code == 0, res3.output
    assert "Eligible: 2 | Filtered: 1 | Removed: 1 | Alerts: 1" in res3.output
    assert len(sent_texts) == 3
    assert "New Python SQL bounty" in sent_texts[2]


def test_cli_scan_retries_failed_notification_without_duplicate_for_succeeded(
    tmp_path: Path, monkeypatch
) -> None:
    db_file = tmp_path / "retry_cli.db"
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "database:\n"
        f"  path: {db_file.as_posix()}\n"
        "sources:\n"
        "  remote_job:\n"
        "    enabled: false\n"
        "notifier:\n"
        "  telegram_enabled: true\n"
        "  discord_enabled: false\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setattr("earn_radar.notifier.dispatcher.time.sleep", lambda _: None)

    sent_titles: list[str] = []
    fail_second = True
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8")
        if fail_second and "Second Python bounty" in body:
            return httpx.Response(500, json={"ok": False})
        sent_titles.append(body)
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(
        "earn_radar.notifier.dispatcher.httpx.Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )

    opp1 = Opportunity(
        source="github_bounty",
        external_id="r-1",
        kind="bounty",
        title="First Python bounty",
        url="https://github.com/org/repo/issues/11",
        repo_or_company="org/repo",
        language="python",
        reward_usd=300.0,
        created_at="2026-12-14T00:00:00Z",
    )
    opp2 = Opportunity(
        source="github_bounty",
        external_id="r-2",
        kind="bounty",
        title="Second Python bounty",
        url="https://github.com/org/repo/issues/12",
        repo_or_company="org/repo",
        language="python",
        reward_usd=200.0,
        created_at="2026-12-14T00:00:00Z",
    )
    actionable(opp1)
    actionable(opp2)
    monkeypatch.setattr("earn_radar.cli.refresh_github_opportunity", mock_refresh)
    monkeypatch.setattr("earn_radar.cli.GitHubBountyHunter.fetch", lambda self: [opp1, opp2])

    # Run 1: opp1 succeeds, opp2 fails -> only opp1 marked notified.
    res1 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res1.exit_code == 0, res1.output
    assert "Alerts: 1" in res1.output
    assert len(sent_titles) == 1
    assert "First Python bounty" in sent_titles[0]

    # Run 2: Telegram recovers -> opp2 is retried and sent; opp1 is NOT re-sent.
    fail_second = False
    res2 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res2.exit_code == 0, res2.output
    assert "Alerts: 1" in res2.output
    assert len(sent_titles) == 2
    assert "Second Python bounty" in sent_titles[1]

    # Run 3: both notified -> 0 alerts.
    res3 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res3.exit_code == 0, res3.output
    assert "Alerts: 0" in res3.output
    assert len(sent_titles) == 3
    assert json.loads(sent_titles[-1])["disable_notification"] is True


def test_scan_promotes_issue_found_by_opire_and_notifies_once(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "source_switch.db"
    cfg_file = tmp_path / "config.yaml"

    def write_config(github: bool, opire: bool) -> None:
        cfg_file.write_text(
            f"database:\n  path: {db_file.as_posix()}\n"
            f"sources:\n  github_bounty:\n    enabled: {str(github).lower()}\n"
            f"  opire_board:\n    enabled: {str(opire).lower()}\n"
            "  remote_job:\n    enabled: false\n"
            "notifier:\n  telegram_enabled: true\n",
            encoding="utf-8",
        )

    old = Opportunity(source="github_bounty", external_id="42", kind="bounty",
        title="Python fix", url="https://github.com/acme/repo/issues/9",
        repo_or_company="acme/repo", language="python", reward_usd=0,
        created_at="2026-12-14T00:00:00Z")
    actionable(old)
    fresh = old.model_copy(deep=True)
    fresh.reward_usd = 10
    actionable(fresh)
    monkeypatch.setattr("earn_radar.cli.GitHubBountyHunter.fetch", lambda self: [old])
    monkeypatch.setattr("earn_radar.cli.OpireBoardHunter.fetch", lambda self: [fresh])
    monkeypatch.setattr("earn_radar.cli.refresh_github_opportunity", mock_refresh)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    sent = []
    real_client = httpx.Client
    monkeypatch.setattr("earn_radar.notifier.dispatcher.httpx.Client", lambda **kwargs:
        real_client(transport=httpx.MockTransport(
            lambda request: sent.append(json.loads(request.content)) or httpx.Response(200, json={"ok": True})
        )))

    write_config(github=True, opire=False)
    first = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert first.exit_code == 0, first.output
    assert "Alerts: 0" in first.output

    write_config(github=False, opire=True)
    second = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert second.exit_code == 0, second.output
    assert "Alerts: 1" in second.output
    alert_payloads = [payload for payload in sent if not payload.get("disable_notification", False)]
    assert len(alert_payloads) == 1

    third = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert third.exit_code == 0, third.output
    assert "Alerts: 0" in third.output
    assert len([payload for payload in sent if not payload.get("disable_notification", False)]) == 1
    assert sent[-1]["disable_notification"] is True


def test_scan_reports_no_eligible_items_when_final_refresh_fails(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "refresh-fail.db"
    cfg_file = tmp_path / "refresh-fail.yaml"
    cfg_file.write_text(
        "sources:\n  github_bounty:\n    enabled: true\n  remote_job:\n    enabled: false\n"
        "  opire_board:\n    enabled: false\n  issuehunt:\n    enabled: false\n  superteam_earn:\n    enabled: false\n",
        encoding="utf-8",
    )
    candidate = Opportunity(
        source="github_bounty", external_id="refresh-fail", kind="bounty",
        title="Python webhook fix", url="https://github.com/org/repo/issues/999",
        language="python", repo_or_company="org/repo", reward_usd=25,
        created_at="2026-12-14T00:00:00Z",
    )
    actionable(candidate)
    candidate.source_state = "open"
    monkeypatch.setattr("earn_radar.cli.GitHubBountyHunter.fetch", lambda self: [candidate])
    monkeypatch.setattr("earn_radar.cli.refresh_github_opportunity", lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("gone")))

    result = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert result.exit_code == 0, result.output
    assert "Eligible: 0 | Filtered: 1 | Removed: 1" in result.output
    assert Database(db_file).list_opportunities(category="all") == []


def test_scan_discards_issuehunt_pool_without_confirmed_individual_payout(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "issuehunt.db"
    cfg_file = tmp_path / "issuehunt.yaml"
    cfg_file.write_text(
        "sources:\n"
        "  github_bounty:\n    enabled: false\n"
        "  opire_board:\n    enabled: false\n"
        "  issuehunt:\n    enabled: true\n    limit: 10\n"
        "  remote_job:\n    enabled: false\n",
        encoding="utf-8",
    )
    opportunity = Opportunity(
        source="github_bounty", external_id="100", kind="bounty",
        title="Python feature", url="https://github.com/acme/python/issues/1",
        repo_or_company="acme/python", language="python", created_at="2026-12-14T00:00:00Z",
        verified_at=datetime.now(timezone.utc).isoformat(),
        raw_json=json.dumps({
            "state": "open",
            "html_url": "https://github.com/acme/python/issues/1",
            "body": "Implement Python support.",
            "issuehunt": {"funded": True, "pool_usd": 20, "share_confirmed": False,
                           "no_upfront_cost_verified": True},
        }),
    )
    monkeypatch.setattr("earn_radar.cli.IssueHuntHunter.fetch", lambda self: [opportunity])
    result = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert result.exit_code == 0, result.output
    assert "Discovered via issuehunt: 1" in result.output
    assert "Alerts: 0" in result.output
    assert "Eligible: 0 | Filtered: 1" in result.output
    assert Database(db_file).list_opportunities(category="all") == []


def test_list_formats_numeric_string_superteam_pool_safely(tmp_path: Path) -> None:
    db = Database(tmp_path / "superteam-list.db")
    db.migrate()
    opportunity = Opportunity(
        source="superteam_earn", external_id="superteam-1", kind="bounty",
        title="Python challenge", url="https://superteam.fun/earn/listing/python-challenge",
        language="python", created_at="2026-12-14T00:00:00Z",
        raw_json=json.dumps({"state": "open", "body": "", "reward_pool": "20", "token": "USDC",
            "superteam_earn": {"competitive": True, "share_confirmed": False}}),
        source_state="open", verified_at=datetime.now(timezone.utc).isoformat(),
    )
    db.upsert_opportunities([opportunity])

    result = runner.invoke(app, ["list", "--db", str(tmp_path / "superteam-list.db"), "--category", "all"])
    assert result.exit_code == 0, result.output
    assert "Prize pool" in result.output and "20 USDC;" in result.output and "payout TBD" in result.output


@pytest.mark.parametrize(
    "scenario", ["empty", "ineligible", "source_error", "partial_success", "verification_error", "disabled", "delivery_error"]
)
def test_scan_silent_status_matches_scan_result(tmp_path, monkeypatch, scenario) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "sources:\n  github_bounty:\n    enabled: " + ("false" if scenario == "disabled" else "true")
        + "\n  remote_job:\n    enabled: false\nnotifier:\n  telegram_enabled: true\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    payloads = []
    original_client = httpx.Client

    def handler(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(500 if scenario == "delivery_error" else 200, json={"ok": scenario != "delivery_error"})

    monkeypatch.setattr("earn_radar.notifier.dispatcher.httpx.Client", lambda **kwargs: original_client(transport=httpx.MockTransport(handler)))
    opportunity = Opportunity(source="github_bounty", external_id="silent", kind="bounty", title="Python task", url="https://github.com/org/repo/issues/9", created_at="2026-12-14", reward_usd=20)
    if scenario in {"delivery_error", "partial_success", "verification_error"}:
        actionable(opportunity)

    def fetch(hunter):
        if scenario in {"source_error", "partial_success"}:
            hunter.errors.append("GitHub returned HTTP 503")
        return [opportunity] if scenario in {"ineligible", "delivery_error", "partial_success", "verification_error"} else []

    def refresh(opp, **kwargs):
        if scenario == "verification_error":
            raise GitHubVerificationError("Unable to verify current GitHub issue terms/state", status_code=503)
        return mock_refresh(opp)

    monkeypatch.setattr("earn_radar.cli.GitHubBountyHunter.fetch", fetch)
    monkeypatch.setattr("earn_radar.cli.refresh_github_opportunity", refresh)
    result = runner.invoke(app, ["scan", "--config", str(cfg), "--db", str(tmp_path / "test.db")])
    assert result.exit_code == 0, result.output
    assert f"Alerts: {int(scenario == 'partial_success')}" in result.output
    if scenario == "disabled":
        assert not payloads
        assert "Telegram scan status sent" not in result.output
    elif scenario == "delivery_error":
        assert len(payloads) == 1
        assert not payloads[0].get("disable_notification", False)
        assert "Telegram scan status sent" not in result.output
    else:
        assert len(payloads) == (2 if scenario == "partial_success" else 1)
        assert payloads[-1]["disable_notification"] is True
        assert "Telegram scan status sent (silent)." in result.output
        message = payloads[-1]["text"]
        if scenario in {"source_error", "partial_success"}:
            assert "1 lỗi" in message
            assert "GitHub returned HTTP 503" in message
            assert f"Task mới đủ điều kiện: {int(scenario == 'partial_success')}" in message
        elif scenario == "verification_error":
            assert "1 lỗi" in message
            assert opportunity.url in message
            assert "HTTP 503" in message
            assert "HTTP 503" in result.output
        elif scenario == "empty":
            assert "Cơ hội đã quét: 0" in message
        else:
            assert "Cơ hội đã quét: 1" in message
            assert "Đủ điều kiện: 0" in message
