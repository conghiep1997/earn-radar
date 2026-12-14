"""Unit tests for config loader."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from earn_radar.config import load_config


def test_load_config_defaults_when_missing(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nonexistent.yaml")
    assert cfg.filters.min_hourly_usd == 5.0
    assert cfg.filters.min_bounty_usd == 50.0


def test_load_config_require_exists_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.yaml", require_exists=True)


def test_load_config_invalid_bounds(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("sources:\n  github_bounty:\n    per_page: 500\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_config(bad)
