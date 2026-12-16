"""Unit tests for config loader."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from earn_radar.config import load_config


def test_load_config_defaults_when_missing(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nonexistent.yaml")
    assert cfg.filters.min_hourly_usd == 0.0
    assert cfg.filters.min_bounty_usd == 0.0
    assert cfg.filters.target_stacks == []
    assert cfg.sources.opire_board.enabled is False
    assert cfg.sources.issuehunt.enabled is False
    assert cfg.sources.superteam_earn.enabled is False
    assert 'remotive' not in cfg.sources.remote_job.providers


def test_default_remote_job_providers_avoid_remotive_on_fast_scan_schedule() -> None:
    cfg = load_config(Path(__file__).parents[1] / 'config.yaml', require_exists=True)
    assert cfg.sources.remote_job.enabled is True
    assert cfg.sources.remote_job.providers == ['remoteok', 'weworkremotely', 'hn_hiring', 'jobicy', 'lever']
    assert cfg.filters.target_stacks == []
    assert all('language:' not in query and '-linked:pr' not in query
               for query in cfg.sources.github_bounty.queries)


def test_load_config_require_exists_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.yaml", require_exists=True)


def test_load_config_invalid_bounds(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("sources:\n  github_bounty:\n    per_page: 500\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_config(bad)


def test_discovery_config_accepts_text_queries_and_bounded_pagination(tmp_path: Path) -> None:
    config = tmp_path / 'discovery.yaml'
    config.write_text('sources:\n  github_bounty:\n    queries: ["bounty USD", "algora.io"]\n    per_page: 50\n    max_pages: 2\n', encoding='utf-8')
    source = load_config(config).sources.github_bounty
    assert source.queries == ['bounty USD', 'algora.io']
    assert source.per_page == 50 and source.max_pages == 2


@pytest.mark.parametrize('options', ['max_pages: 11', 'max_pages: 0', 'per_page: 0'])
def test_discovery_config_rejects_unbounded_pagination(tmp_path: Path, options: str) -> None:
    config = tmp_path / 'discovery.yaml'
    config.write_text(f'sources:\n  github_bounty:\n    {options}\n', encoding='utf-8')
    with pytest.raises(ValidationError):
        load_config(config)


def test_opire_board_config_validates_link_fetch_limit(tmp_path: Path) -> None:
    config = tmp_path / 'opire.yaml'
    config.write_text('sources:\n  opire_board:\n    enabled: true\n    limit: 10\n', encoding='utf-8')
    source = load_config(config).sources.opire_board
    assert source.enabled is True and source.limit == 10
    config.write_text('sources:\n  opire_board:\n    limit: 101\n', encoding='utf-8')
    with pytest.raises(ValidationError):
        load_config(config)


def test_issuehunt_config_validates_listing_limit(tmp_path: Path) -> None:
    config = tmp_path / 'issuehunt.yaml'
    config.write_text('sources:\n  issuehunt:\n    enabled: true\n    limit: 12\n', encoding='utf-8')
    source = load_config(config).sources.issuehunt
    assert source.enabled is True and source.limit == 12
    config.write_text('sources:\n  issuehunt:\n    limit: 101\n', encoding='utf-8')
    with pytest.raises(ValidationError):
        load_config(config)
