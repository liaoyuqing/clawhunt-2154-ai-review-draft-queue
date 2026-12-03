"""The compose file must be able to start the database the suite needs."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker-compose.yml"


def test_compose_defines_postgres_16_with_a_healthcheck():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "pgvector/pgvector:pg16" in text
    assert "pg_isready" in text
    assert "${PG_PORT:-15433}:5432" in text
    assert "POSTGRES_DB: ${POSTGRES_DB:-ai_review}" in text


def test_compose_takes_the_password_from_the_environment():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?" in text
    assert "POSTGRES_PASSWORD: postgres" not in text


def test_compose_mounts_the_extension_bootstrap():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "./docker/initdb:/docker-entrypoint-initdb.d:ro" in text
    assert (ROOT / "docker" / "initdb" / "001-extensions.sql").exists()
