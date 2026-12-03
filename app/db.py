"""Engine and session plumbing. Engines are created lazily, keyed by URL."""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings, require_database_url

_engines: dict[str, Engine] = {}
_factories: dict[str, sessionmaker[Session]] = {}


def get_engine() -> Engine:
    url = require_database_url(get_settings())
    engine = _engines.get(url)
    if engine is None:
        engine = create_engine(url, pool_pre_ping=True, future=True)
        _engines[url] = engine
    return engine


def get_session_factory() -> sessionmaker[Session]:
    url = require_database_url(get_settings())
    factory = _factories.get(url)
    if factory is None:
        factory = sessionmaker(bind=get_engine(), expire_on_commit=False, autoflush=False)
        _factories[url] = factory
    return factory


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed afterwards."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def reset_engines() -> None:
    """Drop cached engines so a test or a worker can switch database URLs."""
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()
    _factories.clear()
