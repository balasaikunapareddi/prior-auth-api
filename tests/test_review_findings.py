"""Tests added from the independent review of the first build.

Each test here pins a specific finding: a bug that was fixed, or a
gap the reviewer showed had no coverage. If one of these fails, the
fix regressed — read the finding number in the comment.
"""

import threading
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from prior_auth import clock
from prior_auth.models import (
    Base,
    Coverage,
    PriorAuthRequest,
    Procedure,
    User,
)
from prior_auth.seed_data import seed
from prior_auth.services import review as review_service
from prior_auth.services.helpers import derive_outcome
from prior_auth.services.submissions import one_year_out
from tests.conftest import (
    ADMIN,
    MEMBER_JORDAN,
    OFFICE_HARBOR,
    OFFICE_PRAIRIE,
    REVIEWER_1,
    REVIEWER_2,
    REVIEWER_3,
    submit,
    submit_and_get_id,
    valid_payload,
)


def _decide(client, request_id, headers, decisions):
    return client.post(
        f"/requests/{request_id}/decision",
        json={"decisions": decisions},
        headers=headers,
    )


def _claim_and_get_proc(client, request_id):
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    return client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]


# --- Finding #9 (test gap): the timezone rule needs a boundary test. ---


def test_timezone_boundary_honolulu_vs_new_york(client):
    # 06:00 UTC on Nov 25 is 01:00 in New York (Nov 25) but 20:00 in
    # Honolulu (still Nov 24). A Nov 24 date of service is past in New
    # York and still today in Honolulu.
    clock.set_fixed_now(datetime(2026, 11, 25, 6, 0, tzinfo=timezone.utc))
    past = submit(client, date_of_service="2026-11-24")
    assert past.status_code == 422
    assert "DATE_IN_PAST" in [e["code"] for e in past.json()["error"]["errors"]]
    ok = submit(client, OFFICE_HARBOR, patient_id="p-005")  # wrong practice, ignore
    assert ok.status_code == 422
    from tests.conftest import OFFICE_ALOHA

    ok = submit(client, OFFICE_ALOHA, patient_id="p-005", date_of_service="2026-11-24")
    assert ok.status_code == 201, ok.text


# --- Finding #2: overlapping coverage windows must not 500. ---


def test_overlapping_coverage_windows_do_not_crash(client, session):
    session.add(
        Coverage(
            patient_id="p-001",
            plan_name="Oxbridge Platinum",
            effective_from=date(2026, 1, 1),
            effective_to=date(2026, 12, 31),
        )
    )
    session.commit()
    resp = submit(client, date_of_service="2026-12-15")
    assert resp.status_code == 201, resp.text


# --- Finding #5: schema-invalid submissions must reach support search. ---


def test_schema_rejection_is_recorded_for_support(client):
    resp = client.post(
        "/requests", json=valid_payload(procedures=[]), headers=OFFICE_HARBOR
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "SUBMISSION_REJECTED"
    found = client.get(
        "/support/attempts",
        params={"patient_id": "p-001", "error_code": "TOO_FEW_ITEMS"},
        headers=ADMIN,
    )
    assert found.status_code == 200
    assert len(found.json()) >= 1


def test_unknown_field_rejection_is_recorded_for_support(client):
    payload = valid_payload()
    payload["bogus_field"] = 1
    resp = client.post("/requests", json=payload, headers=OFFICE_HARBOR)
    assert resp.status_code == 422
    found = client.get(
        "/support/attempts",
        params={"patient_id": "p-001", "error_code": "UNKNOWN_FIELD"},
        headers=ADMIN,
    )
    assert len(found.json()) >= 1


# --- Finding #6: one error envelope everywhere. ---


def test_missing_token_is_401_with_envelope(client):
    resp = client.get("/requests")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"
    assert "detail" not in resp.json()


def test_forbidden_is_envelope_not_detail(client):
    resp = client.post("/requests", json=valid_payload(), headers=MEMBER_JORDAN)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"
    assert "detail" not in resp.json()


def test_schema_error_is_envelope_with_field_errors(client):
    resp = client.post(
        "/requests", json=valid_payload(procedures=[]), headers=OFFICE_HARBOR
    )
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "SUBMISSION_REJECTED"
    assert error["errors"][0]["field"] == "procedures"
    assert "fix" in error["errors"][0]


# --- Finding #7: the seeded decided request has a real audit trail. ---


def test_seeded_decided_request_has_audit_trail(client):
    resp = client.get("/requests/req-seed-decided/audit", headers=ADMIN)
    assert resp.status_code == 200
    actions = [e["action"] for e in resp.json()]
    assert actions == ["submitted", "claimed", "decided"]
    assert resp.json()[-1]["actor_user_id"] == "reviewer-1"


def test_seeded_queued_request_has_submitted_audit_event(client):
    resp = client.get("/requests/req-seed-queued/audit", headers=ADMIN)
    assert [e["action"] for e in resp.json()] == ["submitted"]


# --- Finding #1: seeding twice changes nothing. ---


def test_seed_is_idempotent(session):
    from sqlalchemy import func, select

    from prior_auth.models import AuditEvent

    seed(session)
    seed(session)
    request_count = session.execute(
        select(func.count()).select_from(PriorAuthRequest)
    ).scalar()
    assert request_count == 2
    audit_count = session.execute(
        select(func.count())
        .select_from(AuditEvent)
        .where(AuditEvent.request_id == "req-seed-decided")
    ).scalar()
    assert audit_count == 3


# --- Finding #8: concurrent claims — exactly one wins. ---


def test_concurrent_claims_only_one_wins(tmp_path):
    """Two threads claiming the same request through the service layer,
    each with its own connection to one shared SQLite file. The atomic
    UPDATE means exactly one gets 200 and the other gets 409."""
    db_file = tmp_path / "race.db"
    url = f"sqlite:///{db_file}"
    engines = []
    for _ in range(2):
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 10})

        @event.listens_for(engine, "connect")
        def _fk(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        engines.append(engine)
    Base.metadata.create_all(bind=engines[0])
    clock.set_fixed_now(datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc))
    maker0 = sessionmaker(bind=engines[0], autoflush=False, autocommit=False, future=True)
    with maker0() as s:
        seed(s)
        from prior_auth.schemas import SubmitRequestInput
        from prior_auth.services import submissions

        office = s.get(User, "office-harbor")
        req = submissions.submit_request(
            s,
            office,
            SubmitRequestInput(
                patient_id="p-001",
                procedures=[{"code": "72148", "units": 1}],
                diagnosis_icd10="M54.5",
                date_of_service=date(2026, 12, 15),
            ),
        )
        request_id = req.id

    barrier = threading.Barrier(2)
    results = []

    def _try_claim(engine, reviewer_id):
        maker = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
        with maker() as s:
            user = s.get(User, reviewer_id)
            barrier.wait(timeout=10)
            try:
                review_service.claim_request(s, user, request_id)
                results.append(200)
            except Exception as exc:  # noqa: BLE001 — the loser raises
                results.append(getattr(exc, "status_code", 500))

    t1 = threading.Thread(target=_try_claim, args=(engines[0], "reviewer-1"))
    t2 = threading.Thread(target=_try_claim, args=(engines[1], "reviewer-3"))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert sorted(results) == [200, 409]


def test_atomic_status_change_returns_false_second_time(session):
    from prior_auth.services.review import _atomic_status_change

    ok = _atomic_status_change(
        session,
        "req-seed-queued",
        [PriorAuthRequest.status == "submitted"],
        {"status": "claimed", "claimed_by_user_id": "reviewer-1"},
    )
    assert ok is True
    again = _atomic_status_change(
        session,
        "req-seed-queued",
        [PriorAuthRequest.status == "submitted"],
        {"status": "claimed", "claimed_by_user_id": "reviewer-3"},
    )
    assert again is False


# --- Finding #9: audit order is deterministic at tied timestamps. ---


def test_audit_order_stable_under_tied_timestamps(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "approved"}],
    )
    events = client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    assert [e["action"] for e in events] == ["submitted", "claimed", "decided"]
    ids = [e["id"] for e in events]
    assert ids == sorted(ids)  # ULIDs sort in creation order


# --- Finding #3: the conflict rule applies to reading, not just claiming. ---


def test_treating_reviewer_cannot_read_the_case(client):
    # Dr. Alex Chen (reviewer-2) treats Casey Nguyen (p-003).
    request_id = submit_and_get_id(
        client, OFFICE_PRAIRIE, patient_id="p-003", date_of_service="2026-12-15"
    )
    queue = client.get("/queue", headers=REVIEWER_2).json()
    assert all(r["patient_id"] != "p-003" for r in queue)
    assert client.get(f"/requests/{request_id}", headers=REVIEWER_2).status_code == 404
    assert client.get(f"/requests/{request_id}/audit", headers=REVIEWER_2).status_code == 404


def test_queue_items_never_carry_a_clinical_note(client):
    queue = client.get("/queue", headers=REVIEWER_1).json()
    assert len(queue) >= 1
    assert all("clinical_note" not in item for item in queue)


# --- Finding #14: reassigning to the current claimer is a no-op. ---


def test_reassign_to_same_reviewer_writes_no_audit_event(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    resp = client.post(
        f"/requests/{request_id}/reassign",
        json={"reviewer_id": "reviewer-1"},
        headers=ADMIN,
    )
    assert resp.status_code == 200
    actions = [
        e["action"]
        for e in client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    ]
    assert actions == ["submitted", "claimed"]


# --- Finding #15: a half-decided request is pending, not partially approved. ---


def test_derive_outcome_with_pending_procedure_is_pending():
    request = PriorAuthRequest(id="x", patient_id="p-001", practice_id="practice-harbor")
    request.procedures = [
        Procedure(code="72148", units=1, status="approved"),
        Procedure(code="70553", units=1, status="pending"),
    ]
    assert derive_outcome(request) == "pending"
    request.procedures[1].status = "denied"
    assert derive_outcome(request) == "partially_approved"
    request.procedures[0].status = "denied"
    assert derive_outcome(request) == "denied"


# --- Finding #26: unknown status filter is a 422, not a silent []. ---


def test_unknown_status_filter_is_422(client):
    resp = client.get("/requests", params={"status": "bogus"}, headers=ADMIN)
    assert resp.status_code == 422


# --- Finding #20: duplicate procedure lines are rejected. ---


def test_duplicate_procedure_lines_rejected(client):
    resp = submit(
        client,
        procedures=[{"code": "72148", "units": 1}, {"code": "72148", "units": 1}],
    )
    assert resp.status_code == 422
    assert "DUPLICATE_PROCEDURE" in [e["code"] for e in resp.json()["error"]["errors"]]


# --- Finding #2 (coverage): first-day boundary is inclusive. ---


def test_coverage_first_day_accepted(client, session):
    session.add(
        Coverage(
            patient_id="p-004",
            plan_name="Oxbridge Gold",
            effective_from=date(2026, 12, 15),
            effective_to=date(2027, 6, 30),
        )
    )
    session.commit()
    resp = submit(
        client, OFFICE_PRAIRIE, patient_id="p-004", date_of_service="2026-12-15"
    )
    assert resp.status_code == 201, resp.text


# --- Finding #6 (test gaps): queue is reviewer-only; lists need auth. ---


def test_queue_is_reviewer_only(client):
    assert client.get("/queue", headers=ADMIN).status_code == 403
    assert client.get("/queue", headers=OFFICE_HARBOR).status_code == 403
    assert client.get("/queue", headers=MEMBER_JORDAN).status_code == 403


def test_unauthenticated_list_is_401(client):
    assert client.get("/requests").status_code == 401


# --- Finding #27: decision values are case-insensitive. ---


def test_decision_approved_title_case_accepted(client):
    request_id = submit_and_get_id(client)
    proc = _claim_and_get_proc(client, request_id)
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "Approved"}],
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["procedures"][0]["status"] == "approved"


def test_duplicate_decision_for_unknown_procedure_reports_unknown(client):
    request_id = submit_and_get_id(client)
    proc = _claim_and_get_proc(client, request_id)
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [
            {"procedure_id": "nope", "decision": "approved"},
            {"procedure_id": "nope", "decision": "approved"},
        ],
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "UNKNOWN_PROCEDURE"


# --- Finding #21: strict numbers — no bool/string coercion. ---


def test_units_true_is_rejected_not_coerced(client):
    resp = submit(client, procedures=[{"code": "72148", "units": True}])
    assert resp.status_code == 422
    assert "INVALID_TYPE" in [e["code"] for e in resp.json()["error"]["errors"]]


def test_units_string_is_rejected_not_coerced(client):
    resp = submit(client, procedures=[{"code": "72148", "units": "1"}])
    assert resp.status_code == 422


# --- Finding #22: free text has size limits. ---


def test_huge_clinical_note_rejected(client):
    resp = submit(client, clinical_note="x" * 2001)
    assert resp.status_code == 422
    assert "TOO_LONG" in [e["code"] for e in resp.json()["error"]["errors"]]


def test_huge_denial_reason_rejected(client):
    request_id = submit_and_get_id(client)
    proc = _claim_and_get_proc(client, request_id)
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "denied", "denial_reason": "x" * 501}],
    )
    assert resp.status_code == 422


# --- Finding #23: the units_confirmed override is in the audit trail. ---


def test_units_confirmed_override_recorded_in_audit(client):
    request_id = submit_and_get_id(
        client, procedures=[{"code": "72148", "units": 45, "units_confirmed": True}]
    )
    events = client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    submitted = [e for e in events if e["action"] == "submitted"][0]
    assert submitted["details"]["procedures"][0]["units_confirmed"] is True


# --- Finding #13: decide re-checks the conflict. ---


def test_decide_blocked_when_treating_link_added_after_claim(client, session):
    from prior_auth.models import ReviewerPatient

    request_id = submit_and_get_id(client)
    proc = _claim_and_get_proc(client, request_id)
    # The reviewer starts treating the patient after claiming.
    session.add(ReviewerPatient(reviewer_user_id="reviewer-1", patient_id="p-001"))
    session.commit()
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "approved"}],
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "REVIEWER_TREATS_PATIENT"


# --- Finding #12: pagination on list endpoints. ---


def test_requests_list_paginates(client):
    for _ in range(3):
        submit_and_get_id(client)
    page1 = client.get("/requests", params={"limit": 2, "offset": 0}, headers=ADMIN).json()
    page3 = client.get("/requests", params={"limit": 2, "offset": 4}, headers=ADMIN).json()
    assert len(page1) == 2
    assert len(page3) == 1  # 2 seeded + 3 new = 5


def test_support_attempts_paginate(client):
    submit(client, procedures=[])  # rejected attempt
    submit(client, procedures=[])  # another rejected attempt
    page = client.get(
        "/support/attempts", params={"limit": 1}, headers=ADMIN
    ).json()
    assert len(page) == 1


# --- Finding #16: audit rows cannot be updated or deleted. ---


def test_audit_event_cannot_be_updated_or_deleted(session):
    from sqlalchemy import select

    from prior_auth.models import AuditEvent

    event = session.execute(select(AuditEvent)).scalars().first()
    assert event is not None
    event.action = "tampered"
    with pytest.raises(ValueError, match="append-only"):
        session.commit()
    session.rollback()
    with pytest.raises(ValueError, match="append-only"):
        session.delete(event)
        session.commit()
    session.rollback()


# --- Finding #18: /ready reports seeding state. ---


def test_ready_reports_seeded_users(client):
    resp = client.get("/ready")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ready"
    assert resp.json()["seeded_users"] == 9


def test_health_is_ok(client):
    assert client.get("/health").json() == {"status": "ok"}


# --- Finding #28: "a year out" is a calendar year, including leap years. ---


def test_one_year_out_handles_leap_day():
    assert one_year_out(date(2028, 2, 29)) == date(2029, 2, 28)
    assert one_year_out(date(2026, 11, 24)) == date(2027, 11, 24)
    assert one_year_out(date(2027, 2, 28)) == date(2028, 2, 28)
