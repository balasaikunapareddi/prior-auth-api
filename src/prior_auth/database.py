"""Database session management.

One engine, one session factory, one FastAPI dependency. ``get_session``
is overridden in tests to hand out sessions bound to an in-memory SQLite
database, so the whole suite runs with no Docker and no Postgres.
"""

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
