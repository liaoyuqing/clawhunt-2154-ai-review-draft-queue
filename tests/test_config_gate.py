"""Start-up gate: configuration comes from the environment only, never a literal."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import (
    ConfigurationError,
    Settings,
    require_database_url,
    require_service_token,
    validate_runtime_config,
)

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = "postgresql+psycopg://reviewer:secret@db-host:5432/ai_review"


def _settings(token: str = "", database_url: str = DATABASE_URL) -> Settings:
    return Settings(database_url=database_url, service_token=token, subscriber_url="")


def test_require_service_token_rejects_an_empty_value():
    with pytest.raises(ConfigurationError) as excinfo:
        require_service_token(_settings(token=""))
    message = str(excinfo.value)
    assert "REVIEW_SERVICE_TOKEN" in message
    assert "not set" in message


def test_require_service_token_rejects_whitespace_only():
    with pytest.raises(ConfigurationError):
        require_service_token(_settings(token="   "))


def test_require_service_token_returns_the_configured_value():
    assert require_service_token(_settings(token="token-from-environment")) == (
        "token-from-environment"
    )


def test_require_database_url_rejects_an_empty_value():
    with pytest.raises(ConfigurationError) as excinfo:
        require_database_url(_settings(database_url=""))
    assert "DATABASE_URL" in str(excinfo.value)


def test_startup_refuses_to_boot_without_the_token(monkeypatch):
    from app.main import app

    monkeypatch.delenv("REVIEW_SERVICE_TOKEN", raising=False)
    with pytest.raises(ConfigurationError, match="REVIEW_SERVICE_TOKEN"):
        with TestClient(app):
            pass


def test_startup_refuses_to_boot_without_the_database_url(monkeypatch):
    from app.main import app

    monkeypatch.setenv("REVIEW_SERVICE_TOKEN", "token-for-the-startup-check")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ConfigurationError, match="DATABASE_URL"):
        with TestClient(app):
            pass


def test_validate_runtime_config_accepts_a_complete_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("REVIEW_SERVICE_TOKEN", "token-for-the-test")
    settings = validate_runtime_config()
    assert settings.service_token == "token-for-the-test"
    assert settings.database_url == DATABASE_URL


def test_repository_ships_no_default_service_token():
    # The literal is assembled at run time so the check does not introduce it.
    literals = ("-".join(("review", "service", "token")), "changeme", "default-token")
    offenders: list[str] = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        offenders += [f"{path.name}:{literal}" for literal in literals if literal in text]
    assert offenders == []
