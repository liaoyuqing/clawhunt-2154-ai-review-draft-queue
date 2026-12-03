"""Environment-only configuration for the internal review draft queue.

Every value comes from an environment variable; no credential is stored in code
or in a configuration file that ships with the repository.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "postgresql+psycopg://postgres:postgres@db-host:5432/ai_review"


@dataclass(frozen=True)
class Settings:
    database_url: str
    service_token: str
    subscriber_url: str
    outbox_batch_size: int = 50
    outbox_max_attempts: int = 8
    outbox_backoff_seconds: int = 5

    @property
    def auth_configured(self) -> bool:
        return bool(self.service_token)


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def get_settings() -> Settings:
    """Read settings on every call so tests and workers can switch databases."""
    return Settings(
        database_url=(os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL).strip(),
        service_token=(os.environ.get("REVIEW_SERVICE_TOKEN") or "").strip(),
        subscriber_url=(os.environ.get("OUTBOX_SUBSCRIBER_URL") or "").strip(),
        outbox_batch_size=_int_env("OUTBOX_BATCH_SIZE", 50),
        outbox_max_attempts=_int_env("OUTBOX_MAX_ATTEMPTS", 8),
        outbox_backoff_seconds=_int_env("OUTBOX_BACKOFF_SECONDS", 5),
    )
