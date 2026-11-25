"""Database session management.

One engine, one session factory, one FastAPI dependency. ``get_session``
is overridden in tests to hand out sessions bound to an in-memory SQLite
database, so the whole suite runs with no Docker and no Postgres.
"""

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from . import config

engine = create_engine(config.DATABASE_URL, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_session() -> Session:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_from_app(app) -> Iterator[Session]:
    """A session for code that runs outside a route — exception handlers
    in particular. It honours the app's ``dependency_overrides`` (which
    is how tests point the app at an in-memory database), and falls back
    to ``SessionLocal`` in production."""
    override = app.dependency_overrides.get(get_session)
    if override is not None:
        gen = override()
        session = next(gen)
        try:
            yield session
        finally:
            try:
                next(gen)
            except StopIteration:
                pass
    else:
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()
