"""Support search.

When an office calls to say "my submission didn't go through", the
support desk needs to find out what happened. Every submission attempt
is recorded (see ``services/submissions.py``), accepted or rejected,
with the payload the office sent and the exact errors returned. This
module is the search over that record.

Searchable by: patient, practice, outcome (accepted/rejected), error
code, and a date window. Admin-only — these records contain the raw
payloads offices sent, including clinical notes.

One known limitation: the ``error_code`` filter runs in Python,
because the errors live in a JSON column and the portable SQL for
"does this JSON array contain an object with this code" differs
between SQLite and Postgres. At production scale this filter belongs
in the database — a normalized ``attempt_errors`` table, or JSONB
containment on Postgres. The other filters and the pagination run in
SQL.
"""

from datetime import date, datetime, time, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import SubmissionAttempt


def search_attempts(
    session: Session,
    patient_id: str | None = None,
    practice_id: str | None = None,
    outcome: str | None = None,
    error_code: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[SubmissionAttempt]:
    query = select(SubmissionAttempt).order_by(
        SubmissionAttempt.created_at.desc(), SubmissionAttempt.id.desc()
    )
    if patient_id:
        query = query.where(SubmissionAttempt.patient_id == patient_id)
    if practice_id:
        query = query.where(SubmissionAttempt.practice_id == practice_id)
    if outcome:
        query = query.where(SubmissionAttempt.outcome == outcome)
    if from_date:
        start = datetime.combine(from_date, time.min, tzinfo=timezone.utc)
        query = query.where(SubmissionAttempt.created_at >= start)
    if to_date:
        end = datetime.combine(to_date, time.max, tzinfo=timezone.utc)
        query = query.where(SubmissionAttempt.created_at <= end)
    if error_code:
        # See the module docstring: filter in Python, then paginate.
        attempts = list(session.execute(query).scalars())
        attempts = [
            a for a in attempts if any(e.get("code") == error_code for e in (a.errors or []))
        ]
        return attempts[offset : offset + limit]
    query = query.limit(limit).offset(offset)
    return list(session.execute(query).scalars())
