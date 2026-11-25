"""Synthetic seed data. Every name, date and code here is invented.

Practices span the country on purpose — Portland (Maine, Eastern),
Chicago (Central) and Honolulu (Hawaii) — because date-of-service rules
are judged in the practice's local timezone, and a test that only ever
runs in one timezone can't catch a timezone bug.

Coverage is arranged so every validation branch has a patient for it:
active, expiring mid-year, and long lapsed. Reviewer Dr. Alex Chen
treats patient Casey Nguyen, which is what makes the conflict rule
testable with real data instead of a hand-built fixture.

Dates are computed relative to today (via the injectable clock), so the
seed stays usable whenever you run it — nothing here quietly expires.
"""

from datetime import date, timedelta

from sqlalchemy.orm import Session

from . import clock
from .models import (
    Coverage,
    Patient,
    PatientPracticeLink,
    Practice,
    PriorAuthRequest,
    Procedure,
    ReviewerPatient,
    User,
)


def seed(session: Session) -> dict:
    """Wipe and re-seed. Idempotent: safe to run on every fresh start."""
    for table in (
        ReviewerPatient,
        Procedure,
        PriorAuthRequest,
        Coverage,
        PatientPracticeLink,
        User,
        Patient,
        Practice,
    ):
        session.execute(table.__table__.delete())
    session.commit()

    today = clock.now_utc().date()
    year = today.year

    practices = [
        Practice(id="practice-harbor", name="Harbor Family Medicine", timezone="America/New_York"),
        Practice(id="practice-prairie", name="Prairie View Clinic", timezone="America/Chicago"),
        Practice(id="practice-aloha", name="Aloha Care Associates", timezone="Pacific/Honolulu"),
    ]
    session.add_all(practices)

    patients = [
        Patient(id="p-001", full_name="Jordan Ellis", date_of_birth=date(1985, 4, 12)),
        Patient(id="p-002", full_name="Morgan Reyes", date_of_birth=date(1978, 9, 30)),
        Patient(id="p-003", full_name="Casey Nguyen", date_of_birth=date(1992, 1, 25)),
        Patient(id="p-004", full_name="Riley Thompson", date_of_birth=date(1969, 11, 8)),
        Patient(id="p-005", full_name="Avery Brooks", date_of_birth=date(2001, 6, 17)),
    ]
    session.add_all(patients)

    links = [
        PatientPracticeLink(patient_id="p-001", practice_id="practice-harbor"),
        PatientPracticeLink(patient_id="p-002", practice_id="practice-harbor"),
        PatientPracticeLink(patient_id="p-003", practice_id="practice-prairie"),
        PatientPracticeLink(patient_id="p-004", practice_id="practice-prairie"),
        PatientPracticeLink(patient_id="p-005", practice_id="practice-aloha"),
        # Jordan is snowbirding: linked to two practices.
        PatientPracticeLink(patient_id="p-001", practice_id="practice-prairie"),
    ]
    session.add_all(links)

    coverages = [
        # Active all this year.
        Coverage(patient_id="p-001", plan_name="Oxbridge Gold", effective_from=date(year, 1, 1), effective_to=date(year, 12, 31)),
        # Expires mid-year — active early in the year, lapsed later.
        Coverage(patient_id="p-002", plan_name="Oxbridge Silver", effective_from=date(year, 1, 1), effective_to=date(year, 6, 30)),
        # Active through next year.
        Coverage(patient_id="p-003", plan_name="Oxbridge Gold", effective_from=date(year, 1, 1), effective_to=date(year + 1, 12, 31)),
        # Lapsed last year — no active coverage at all.
        Coverage(patient_id="p-004", plan_name="Oxbridge Bronze", effective_from=date(year - 1, 1, 1), effective_to=date(year - 1, 12, 31)),
        # Active from March this year through February next year.
        Coverage(patient_id="p-005", plan_name="Oxbridge Gold", effective_from=date(year, 3, 1), effective_to=date(year + 1, 2, 28)),
    ]
    session.add_all(coverages)

    users = [
        User(id="admin-1", full_name="Sam Okafor", role="admin"),
        User(id="office-harbor", full_name="Pat Nguyen", role="provider_office", practice_id="practice-harbor"),
        User(id="office-prairie", full_name="Lee Kim", role="provider_office", practice_id="practice-prairie"),
        User(id="office-aloha", full_name="Dana Cruz", role="provider_office", practice_id="practice-aloha"),
        User(id="member-jordan", full_name="Jordan Ellis", role="member", patient_id="p-001"),
        User(id="member-casey", full_name="Casey Nguyen", role="member", patient_id="p-003"),
        User(id="reviewer-1", full_name="Dr. Robin Shah", role="reviewer"),
        User(id="reviewer-2", full_name="Dr. Alex Chen", role="reviewer"),
        User(id="reviewer-3", full_name="Nurse Jamie Park", role="reviewer"),
    ]
    session.add_all(users)

    # Dr. Alex Chen treats Casey Nguyen — the conflict case.
    session.add(ReviewerPatient(reviewer_user_id="reviewer-2", patient_id="p-003"))

    session.commit()

    # One request already sitting in the queue, and one already decided,
    # so the API is interesting the moment you start it.
    created = clock.now_utc() - timedelta(days=4)
    queued = PriorAuthRequest(
        id="req-seed-queued",
        patient_id="p-005",
        practice_id="practice-aloha",
        submitted_by_user_id="office-aloha",
        diagnosis_icd10="M54.5",
        date_of_service=today + timedelta(days=16),
        clinical_note="Low back pain, failed conservative care.",
        status="submitted",
        created_at=created,
        updated_at=created,
    )
    decided = PriorAuthRequest(
        id="req-seed-decided",
        patient_id="p-001",
        practice_id="practice-harbor",
        submitted_by_user_id="office-harbor",
        diagnosis_icd10="G47.33",
        date_of_service=today + timedelta(days=4),
        clinical_note="Sleep study requested after home test inconclusive.",
        status="decided",
        claimed_by_user_id="reviewer-1",
        decided_by_user_id="reviewer-1",
        decided_at=created + timedelta(days=1),
        created_at=created,
        updated_at=created,
    )
    session.add_all([queued, decided])
    session.flush()
    session.add_all(
        [
            Procedure(request_id="req-seed-queued", code="72148", units=1, status="pending", created_at=created),
            Procedure(request_id="req-seed-decided", code="95810", units=1, status="approved", created_at=created),
            Procedure(request_id="req-seed-decided", code="95811", units=1, status="denied", denial_reason="Not medically necessary: home sleep test was negative.", created_at=created),
        ]
    )
    session.commit()

    return {
        "practices": [p.id for p in practices],
        "patients": [p.id for p in patients],
        "users": [u.id for u in users],
    }
