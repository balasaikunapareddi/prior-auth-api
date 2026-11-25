#!/usr/bin/env python3
"""One-command end-to-end demo.

Seeds a fresh in-memory database and walks the full flow:
office submits -> reviewer claims -> reviewer decides (approve one
procedure, deny one with a reason) -> member reads their view
(no clinical note, no denial reason) -> admin reads the audit trail.

Prints a clear PASS/FAIL per step and exits non-zero on any failure.

Usage:
    python scripts/demo.py
"""

import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from prior_auth import clock  # noqa: E402
from prior_auth.database import get_session  # noqa: E402
from prior_auth.main import app  # noqa: E402
from prior_auth.models import Base  # noqa: E402
from prior_auth.seed_data import seed  # noqa: E402

FIXED_NOW = "2026-11-24T15:00:00+00:00"


def check(name: str, ok: bool, detail: str = "") -> bool:
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    return ok


def main() -> int:
    from datetime import datetime

    clock.set_fixed_now(datetime.fromisoformat(FIXED_NOW))
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    with TestingSession() as session:
        seed(session)

    def override_session():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = override_session
    client = TestClient(app)
    all_ok = True

    def auth(user_id: str, role: str) -> dict:
        return {"Authorization": f"Bearer {user_id}:{role}"}

    # 1. Office submits a request for Jordan Ellis (MRI lumbar spine).
    dos = (date.fromisoformat("2026-11-24") + timedelta(days=21)).isoformat()
    resp = client.post(
        "/requests",
        json={
            "patient_id": "p-001",
            "procedures": [
                {"code": "72148", "units": 1},
                {"code": "70553", "units": 1},
            ],
            "diagnosis_icd10": "M54.5",
            "date_of_service": dos,
            "clinical_note": "Low back pain, failed 6 weeks of physical therapy.",
        },
        headers=auth("office-harbor", "provider_office"),
    )
    all_ok &= check("office submits request", resp.status_code == 201, f"HTTP {resp.status_code}")
    if resp.status_code != 201:
        print(resp.text)
        return 1
    request_id = resp.json()["id"]
    proc_ids = [p["id"] for p in resp.json()["procedures"]]

    # 2. A bad submission is rejected with actionable errors (and recorded).
    bad = client.post(
        "/requests",
        json={
            "patient_id": "p-001",
            "procedures": [{"code": "72148", "units": 45}],
            "diagnosis_icd10": "M54.5",
            "date_of_service": "2026-11-01",
            "clinical_note": None,
        },
        headers=auth("office-harbor", "provider_office"),
    )
    errors = bad.json().get("error", {}).get("errors", [])
    codes = {e["code"] for e in errors}
    all_ok &= check(
        "bad submission rejected with specific errors",
        bad.status_code == 422 and {"UNITS_TOO_HIGH", "DATE_IN_PAST"} <= codes,
        f"HTTP {bad.status_code}, codes={sorted(codes)}",
    )

    # 3. Reviewer claims it from the queue.
    resp = client.post(f"/requests/{request_id}/claim", headers=auth("reviewer-1", "reviewer"))
    all_ok &= check("reviewer claims request", resp.status_code == 200, f"HTTP {resp.status_code}")

    # 4. Reviewer decides: approve the MRI, deny the second procedure with a reason.
    resp = client.post(
        f"/requests/{request_id}/decision",
        json={
            "decisions": [
                {"procedure_id": proc_ids[0], "decision": "approved"},
                {
                    "procedure_id": proc_ids[1],
                    "decision": "denied",
                    "denial_reason": "Duplicate imaging: 72148 already covers this anatomy.",
                },
            ]
        },
        headers=auth("reviewer-1", "reviewer"),
    )
    body = resp.json()
    all_ok &= check(
        "reviewer decides (approve + deny with reason)",
        resp.status_code == 200 and body["status"] == "decided" and body["outcome"] == "partially_approved",
        f"HTTP {resp.status_code}, outcome={body.get('outcome')}",
    )

    # 5. A second decision is refused — decisions are final.
    resp = client.post(
        f"/requests/{request_id}/decision",
        json={"decisions": [{"procedure_id": proc_ids[0], "decision": "approved"}]},
        headers=auth("reviewer-1", "reviewer"),
    )
    all_ok &= check("second decision refused", resp.status_code == 409, f"HTTP {resp.status_code}")

    # 6. The member sees the outcome but never the note or the reason.
    resp = client.get(f"/requests/{request_id}", headers=auth("member-jordan", "member"))
    member_view = resp.json()
    has_note = "clinical_note" in member_view
    has_reason = any("denial_reason" in p for p in member_view.get("procedures", []))
    outcomes = [(p["code"], p["status"]) for p in member_view.get("procedures", [])]
    all_ok &= check(
        "member view hides note and denial reason",
        resp.status_code == 200 and not has_note and not has_reason,
        f"procedures={outcomes}",
    )

    # 7. The audit trail shows every step, with who did it.
    resp = client.get(f"/requests/{request_id}/audit", headers=auth("admin-1", "admin"))
    actions = [e["action"] for e in resp.json()]
    decided_by = resp.json()[-1].get("details", {}).get("decisions") if resp.json() else None
    all_ok &= check(
        "audit trail complete (submitted, claimed, decided)",
        resp.status_code == 200 and actions == ["submitted", "claimed", "decided"],
        f"actions={actions}",
    )

    # 8. Support can find the rejected attempt.
    resp = client.get(
        "/support/attempts",
        params={"outcome": "rejected", "error_code": "UNITS_TOO_HIGH"},
        headers=auth("admin-1", "admin"),
    )
    attempts = resp.json()
    all_ok &= check(
        "support finds the rejected attempt",
        resp.status_code == 200 and len(attempts) >= 1,
        f"found {len(attempts)} attempt(s)",
    )

    print()
    print("DEMO " + ("PASSED" if all_ok else "FAILED"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
