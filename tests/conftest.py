"""Fixtures for a real PostgreSQL 16 test database.

The suite refuses to run without TEST_DATABASE_URL: there is no SQLite fallback,
because the acceptance behaviour depends on PostgreSQL unique indexes, JSONB and
transactional DDL.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from alembic import command
from tests.support import TEST_TOKEN, build_payload

ROOT = Path(__file__).resolve().parents[1]


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.exit(
            "TEST_DATABASE_URL is required; point it at a PostgreSQL 16 database "
            "before running the suite",
            returncode=2,
        )
    return url


@pytest.fixture(scope="session", autouse=True)
def prepared_database() -> Iterator[None]:
    os.environ["DATABASE_URL"] = _database_url()
    os.environ["REVIEW_SERVICE_TOKEN"] = TEST_TOKEN
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")
    yield


@pytest.fixture(autouse=True)
def clean_tables() -> Iterator[None]:
    yield
    from app.db import get_session_factory

    with get_session_factory()() as session:
        session.execute(text("TRUNCATE TABLE ai_draft_events, drafts RESTART IDENTITY CASCADE"))
        session.commit()


@pytest.fixture()
def client() -> Iterator[TestClient]:
    from app.main import app

    with TestClient(app) as test_client:
        test_client.headers.update({"X-Service-Token": TEST_TOKEN})
        yield test_client


@pytest.fixture()
def db() -> Iterator[Session]:
    from app.db import get_session_factory

    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def payload() -> Callable[..., dict[str, Any]]:
    def factory(**overrides: Any) -> dict[str, Any]:
        return build_payload(**overrides)

    return factory


def count_rows(session: Session, table: str) -> int:
    return int(session.execute(text(f"select count(*) from {table}")).scalar_one())
