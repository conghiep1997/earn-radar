"""Configuration loader for earn-radar."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class DatabaseConfig(BaseModel):
    path: str = "earn_radar.db"


class FiltersConfig(BaseModel):
    # An empty list accepts every skill area, including non-technical work.
    target_stacks: list[str] = Field(default_factory=list)
    min_hourly_usd: float = Field(default=0.0, ge=0.0)
    min_bounty_usd: float = Field(default=0.0, ge=0.0)


class GitHubBountySourceConfig(BaseModel):
    enabled: bool = True
    labels: list[str] = Field(default_factory=lambda: ["bounty", "reward"])
    per_page: int = Field(default=50, ge=1, le=100)
    max_pages: int = Field(default=2, ge=1, le=10)
    queries: list[str] = Field(default_factory=list, max_length=20)


class RemoteJobSourceConfig(BaseModel):
    enabled: bool = True
    providers: list[str] = Field(
        default_factory=lambda: ["remoteok", "weworkremotely", "hn_hiring"]
    )
    limit_per_provider: int = Field(default=20, ge=1, le=100)


class OpireBoardSourceConfig(BaseModel):
    enabled: bool = False
    limit: int = Field(default=20, ge=1, le=100)


class IssueHuntSourceConfig(BaseModel):
    enabled: bool = False
    limit: int = Field(default=20, ge=1, le=100)


class SuperteamEarnSourceConfig(BaseModel):
    enabled: bool = False
    limit: int = Field(default=20, ge=1, le=100)


class GitpaySourceConfig(BaseModel):
    enabled: bool = False
    payout_ready: bool = False
    limit: int = Field(default=20, ge=1, le=100)
    max_pages: int = Field(default=1, ge=1, le=5)


class DevPoolSourceConfig(BaseModel):
    enabled: bool = False
    limit: int = Field(default=20, ge=1, le=50)


class SourcesConfig(BaseModel):
    devpool: DevPoolSourceConfig = Field(default_factory=DevPoolSourceConfig)
    gitpay: GitpaySourceConfig = Field(default_factory=GitpaySourceConfig)
    github_bounty: GitHubBountySourceConfig = Field(default_factory=GitHubBountySourceConfig)
    opire_board: OpireBoardSourceConfig = Field(default_factory=OpireBoardSourceConfig)
    issuehunt: IssueHuntSourceConfig = Field(default_factory=IssueHuntSourceConfig)
    superteam_earn: SuperteamEarnSourceConfig = Field(default_factory=SuperteamEarnSourceConfig)
    remote_job: RemoteJobSourceConfig = Field(default_factory=RemoteJobSourceConfig)


class NotifierConfig(BaseModel):
    telegram_enabled: bool = False
    discord_enabled: bool = False


class AppConfig(BaseModel):
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    filters: FiltersConfig = Field(default_factory=FiltersConfig)
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    notifier: NotifierConfig = Field(default_factory=NotifierConfig)


def load_dotenv_file(env_path: str | Path = ".env") -> None:
    """Load key=value pairs from .env into os.environ if not already set."""
    path = Path(env_path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def load_config(path: str | Path = "config.yaml", *, require_exists: bool = False) -> AppConfig:
    """Load YAML configuration, falling back to defaults if file does not exist."""
    load_dotenv_file()
    cfg_path = Path(path)
    if not cfg_path.exists():
        if require_exists:
            raise FileNotFoundError(f"Config file not found: {cfg_path}")
        return AppConfig()
    raw: Any = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    if raw is None:
        return AppConfig()
    if not isinstance(raw, dict):
        raise ValueError(f"Config file must be a YAML mapping: {cfg_path}")
    return AppConfig.model_validate(raw)
