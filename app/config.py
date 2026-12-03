"""Environment-only configuration for the internal review draft queue.

Every value comes from an environment variable; no credential is stored in code
or in a configuration file that ships with the repository. The functions at the
bottom are the start-up gate: a missing DATABASE_URL or REVIEW_SERVICE_TOKEN
must stop the process instead of silently falling back to a literal.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

ENV_DATABASE_URL = "DATABASE_URL"
ENV_SERVICE_TOKEN = "REVIEW_SERVICE_TOKEN"


class ConfigurationError(RuntimeError):
    """A required environment variable is missing; the process must not start."""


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
        database_url=(os.environ.get(ENV_DATABASE_URL) or "").strip(),
        service_token=(os.environ.get(ENV_SERVICE_TOKEN) or "").strip(),
        subscriber_url=(os.environ.get("OUTBOX_SUBSCRIBER_URL") or "").strip(),
        outbox_batch_size=_int_env("OUTBOX_BATCH_SIZE", 50),
        outbox_max_attempts=_int_env("OUTBOX_MAX_ATTEMPTS", 8),
        outbox_backoff_seconds=_int_env("OUTBOX_BACKOFF_SECONDS", 5),
    )


def require_service_token(settings: Settings) -> str:
    """Return the shared credential, or refuse to start.

    There is no built-in fallback: an unset REVIEW_SERVICE_TOKEN raises
    ConfigurationError with an actionable message, so the process fails at
    start-up rather than accepting calls with an empty or default credential.
    """
    token = settings.service_token.strip()
    if not token:
        raise ConfigurationError(
            "REVIEW_SERVICE_TOKEN is not set: export the shared service credential "
            "before starting the service. This build ships no default token."
        )
    return token


def require_database_url(settings: Settings) -> str:
    """Return the PostgreSQL URL, or refuse to start when it is missing."""
    url = settings.database_url.strip()
    if not url:
        raise ConfigurationError(
            "DATABASE_URL is not set: export the PostgreSQL 16 connection string "
            "before starting the service or running alembic upgrade head."
        )
    return url


def validate_runtime_config(settings: Settings | None = None) -> Settings:
    """Start-up gate: both required variables must be present and non-empty."""
    current = settings or get_settings()
    require_database_url(current)
    require_service_token(current)
    return current
