"""Support endpoints: find out what happened to a submission.

Admin-only. These records contain the raw payloads offices sent, so
they stay behind the admin role.
"""

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import require_role
from ..database import get_session
from ..errors import ERROR_RESPONSES, not_found
from ..models import SubmissionAttempt, User
from ..schemas import SubmissionAttemptResponse
from ..services import support

router = APIRouter(tags=["support"])


def _to_response(a: SubmissionAttempt) -> SubmissionAttemptResponse:
    return SubmissionAttemptResponse(
        id=a.id,
        practice_id=a.practice_id,
        submitted_by_user_id=a.submitted_by_user_id,
        patient_id=a.patient_id,
        payload=a.payload,
        outcome=a.outcome,
        errors=a.errors,
        request_id=a.request_id,
        created_at=a.created_at,
    )


@router.get("/support/attempts", response_model=list[SubmissionAttemptResponse], responses=ERROR_RESPONSES)
def list_attempts(
    patient_id: str | None = Query(None),
    practice_id: str | None = Query(None),
    outcome: str | None = Query(None, description="'accepted' or 'rejected'"),
    error_code: str | None = Query(None, description="e.g. NO_ACTIVE_COVERAGE, UNITS_TOO_HIGH"),
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
    limit: int = Query(50, ge=1, le=200, description="Page size (max 200)."),
    offset: int = Query(0, ge=0, description="Rows to skip."),
    user: User = Depends(require_role("admin")),
    session: Session = Depends(get_session),
):
    """Search submission attempts. Newest first."""
    attempts = support.search_attempts(
        session,
        patient_id=patient_id,
        practice_id=practice_id,
        outcome=outcome,
        error_code=error_code,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        offset=offset,
    )
    return [_to_response(a) for a in attempts]


@router.get("/support/attempts/{attempt_id}", response_model=SubmissionAttemptResponse, responses=ERROR_RESPONSES)
def get_attempt(
    attempt_id: str,
    user: User = Depends(require_role("admin")),
    session: Session = Depends(get_session),
):
    attempt = session.get(SubmissionAttempt, attempt_id)
    if attempt is None:
        raise not_found(f"Submission attempt '{attempt_id}'")
    return _to_response(attempt)
