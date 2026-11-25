"""Shared test fixtures.

Every test runs against a fresh in-memory SQLite database with the same
seed data the demo uses, and the clock pinned to Tuesday 2026-11-24,
15:00 UTC. That pins "today" to 2026-11-24 in every practice timezone
(New York 10:00, Chicago 09:00, Honolulu 05:00), so date rules behave
identically on every run, on any machine.
"""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from prior_auth import clock
from prior_auth.database import get_session
from prior_auth.main import app
from prior_auth.models import Base
from prior_auth.seed_data import seed

FIXED_NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    # Foreign keys ON: SQLite defaults them off, which silently allows
    # orphaned rows that Postgres would reject. The suite should catch
    # that class of bug, not hide it.
    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    clock.set_fixed_now(FIXED_NOW)
    with TestingSession() as s:
        seed(s)
        yield s
    clock.clear_fixed_now()


@pytest.fixture()
def client(session):
    TestingSession = sessionmaker(bind=session.bind, autoflush=False, autocommit=False, future=True)

    def override_session():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def auth(user_id: str, role: str) -> dict:
    return {"Authorization": f"Bearer {user_id}:{role}"}


# Shorthand auth headers for the seeded users.
ADMIN = auth("admin-1", "admin")
OFFICE_HARBOR = auth("office-harbor", "provider_office")
OFFICE_PRAIRIE = auth("office-prairie", "provider_office")
OFFICE_ALOHA = auth("office-aloha", "provider_office")
MEMBER_JORDAN = auth("member-jordan", "member")
MEMBER_CASEY = auth("member-casey", "member")
REVIEWER_1 = auth("reviewer-1", "reviewer")
REVIEWER_2 = auth("reviewer-2", "reviewer")  # treats Casey Nguyen (p-003)
REVIEWER_3 = auth("reviewer-3", "reviewer")


def valid_payload(**overrides) -> dict:
    """A valid submission for Jordan Ellis (p-001) from Harbor."""
    payload = {
        "patient_id": "p-001",
        "procedures": [{"code": "72148", "units": 1}],
        "diagnosis_icd10": "M54.5",
        "date_of_service": "2026-12-15",
        "clinical_note": "Low back pain, failed conservative care.",
    }
    payload.update(overrides)
    return payload


def submit(client: TestClient, headers: dict = OFFICE_HARBOR, **overrides):
    return client.post("/requests", json=valid_payload(**overrides), headers=headers)


def submit_and_get_id(client: TestClient, headers: dict = OFFICE_HARBOR, **overrides) -> str:
    resp = submit(client, headers, **overrides)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]
