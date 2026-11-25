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

Seeding is insert-if-absent: running it twice adds nothing, and it
never touches rows it didn't create. That matters, because the audit
trail is the point of this service — a seed step that wiped the
database on every container restart would delete the history the API
exists to keep. A destructive reset exists (``seed(session, wipe=True)``,
``scripts/seed.py --wipe``) but only behind an explicit flag plus an
environment confirmation.
"""

from datetime import date, timedelta

from sqlalchemy.orm import Session

from . import clock
from .models import (
    AuditEvent,
    Coverage,
    Patient,
    PatientPracticeLink,
    Practice,
    PriorAuthRequest,
    Procedure,
    ReviewerPatient,
    SubmissionAttempt,
    User,
)

_WIPE_ORDER = (
    SubmissionAttempt,
    AuditEvent,
    ReviewerPatient,
    Procedure,
    PriorAuthRequest,
    Coverage,
    PatientPracticeLink,
    User,
    Patient,
    Practice,
)


def _wipe(session: Session) -> None:
    """Delete every row, children before parents (so foreign keys hold).
    Only called when the operator explicitly asked for a reset."""
    for table in _WIPE_ORDER:
        session.execute(table.__table__.delete())
    session.commit()


def seed(session: Session, wipe: bool = False) -> dict:
    """Insert the seed data if it isn't there already.

    Safe to run on every fresh start: rows are inserted only when
    absent, and nothing else in the database is touched. Pass
    ``wipe=True`` for a full reset — that deletes audit rows too, so
    it is never the default and never runs at container start.
    """
    if wipe:
        _wipe(session)

    today = clock.now_utc().date()
    year = today.year

    if session.get(Practice, "practice-harbor") is None:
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
        # Explicit flushes in dependency order: SQLAlchemy's automatic
        # flush ordering doesn't reliably sort tables linked only by raw
        # foreign keys (no relationships), and with foreign keys enforced
        # a mis-ordered insert fails instead of silently passing.
        session.flush()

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
        session.flush()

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
        session.flush()

        # Dr. Alex Chen treats Casey Nguyen — the conflict case.
        session.add(ReviewerPatient(reviewer_user_id="reviewer-2", patient_id="p-003"))
        session.commit()

    # One request already sitting in the queue, and one already decided,
    # so the API is interesting the moment you start it. Each seeded
    # request gets the audit events its status implies — a decided
    # request with an empty audit trail would be exactly the "approved
    # with no approver record" failure this service exists to prevent.
    created = clock.now_utc() - timedelta(days=4)
    if session.get(PriorAuthRequest, "req-seed-queued") is None:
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
        session.add(queued)
        session.flush()
        session.add(
            Procedure(request_id="req-seed-queued", code="72148", units=1, status="pending", created_at=created)
        )
        session.add(
            AuditEvent(
                request_id="req-seed-queued",
                actor_user_id="office-aloha",
                action="submitted",
                details={
                    "patient_id": "p-005",
                    "practice_id": "practice-aloha",
                    "procedures": [{"code": "72148", "units": 1, "units_confirmed": False}],
                    "date_of_service": str(today + timedelta(days=16)),
                },
                created_at=created,
            )
        )
        session.commit()

    if session.get(PriorAuthRequest, "req-seed-decided") is None:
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
        session.add(decided)
        session.flush()
        proc_approved = Procedure(request_id="req-seed-decided", code="95810", units=1, status="approved", created_at=created)
        proc_denied = Procedure(request_id="req-seed-decided", code="95811", units=1, status="denied", denial_reason="Not medically necessary: home sleep test was negative.", created_at=created)
        session.add_all([proc_approved, proc_denied])
        session.flush()
        session.add_all(
            [
                AuditEvent(
                    request_id="req-seed-decided",
                    actor_user_id="office-harbor",
                    action="submitted",
                    details={
                        "patient_id": "p-001",
                        "practice_id": "practice-harbor",
                        "procedures": [{"code": "95810", "units": 1, "units_confirmed": False}, {"code": "95811", "units": 1, "units_confirmed": False}],
                        "date_of_service": str(today + timedelta(days=4)),
                    },
                    created_at=created,
                ),
                AuditEvent(
                    request_id="req-seed-decided",
                    actor_user_id="reviewer-1",
                    action="claimed",
                    details={"from_status": "submitted", "to_status": "claimed"},
                    created_at=created + timedelta(hours=12),
                ),
                AuditEvent(
                    request_id="req-seed-decided",
                    actor_user_id="reviewer-1",
                    action="decided",
                    details={
                        "from_status": "claimed",
                        "to_status": "decided",
                        "decisions": [
                            {"procedure_id": proc_approved.id, "code": "95810", "decision": "approved", "denial_reason": None},
                            {"procedure_id": proc_denied.id, "code": "95811", "decision": "denied", "denial_reason": "Not medically necessary: home sleep test was negative."},
                        ],
                    },
                    created_at=created + timedelta(days=1),
                ),
            ]
        )
        session.commit()

    return {
        "practices": ["practice-harbor", "practice-prairie", "practice-aloha"],
        "patients": ["p-001", "p-002", "p-003", "p-004", "p-005"],
        "users": [
            "admin-1",
            "office-harbor",
            "office-prairie",
            "office-aloha",
            "member-jordan",
            "member-casey",
            "reviewer-1",
            "reviewer-2",
            "reviewer-3",
        ],
    }
