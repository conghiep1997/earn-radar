"""Unit tests for Typer CLI commands (scan & list)."""

from pathlib import Path

from typer.testing import CliRunner

from earn_radar.cli import app
from earn_radar.hunters.base import Opportunity

runner = CliRunner()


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
        created_at="2026-12-14T00:00:00Z",
    )

    monkeypatch.setattr("earn_radar.cli.GitHubBountyHunter.fetch", lambda self: [mock_bounty])
    monkeypatch.setattr("earn_radar.cli.RemoteJobHunter.fetch", lambda self: [mock_job])

    res_scan = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res_scan.exit_code == 0
    assert "Inserted: 2" in res_scan.output

    res_scan2 = runner.invoke(app, ["scan", "--config", str(cfg_file), "--db", str(db_file)])
    assert res_scan2.exit_code == 0
    assert "Inserted: 0 | Updated: 2" in res_scan2.output

    res_list = runner.invoke(
        app, ["list", "--kind", "bounty", "--limit", "5", "--config", str(cfg_file), "--db", str(db_file)]
    )
    assert res_list.exit_code == 0
    assert "Fix Typer CLI" in res_list.output


def test_cli_missing_explicit_config_exits_nonzero(tmp_path: Path) -> None:
    res = runner.invoke(app, ["scan", "--config", str(tmp_path / "missing.yaml")])
    assert res.exit_code == 1
