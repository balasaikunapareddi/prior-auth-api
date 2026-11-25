"""Shared service helpers: deriving a request's outcome, recording audit
events, and turning ORM rows into the different audience views.
"""

from sqlalchemy.orm import Session

from .. import clock
from ..models import AuditEvent, PriorAuthRequest
from ..schemas import (
    ProcedureMemberView,
    ProcedureResponse,
    RequestMemberView,
    RequestQueueItem,
    RequestResponse,
)


def derive_outcome(request: PriorAuthRequest) -> str:
    """Request-level outcome, derived from the procedures, never stored.

    * any procedure still undecided -> "pending" (a half-decided request
      is pending, not "partially approved")
    * every procedure approved -> "approved"
    * every procedure denied -> "denied"
    * a mix of approvals and denials, all decided -> "partially_approved"
    """
    statuses = [p.status for p in request.procedures]
    if not statuses or any(s == "pending" for s in statuses):
        return "pending"
    if all(s == "approved" for s in statuses):
        return "approved"
    if all(s == "denied" for s in statuses):
        return "denied"
    return "partially_approved"


def record_audit(
    session: Session,
    request_id: str,
    actor_user_id: str,
    action: str,
    details: dict | None = None,
) -> AuditEvent:
    """Append one audit row. This is the only way audit rows are created,
    and there is no code anywhere that updates or deletes them."""
    event = AuditEvent(
        request_id=request_id,
        actor_user_id=actor_user_id,
        action=action,
        details=details or {},
        created_at=clock.now_utc(),
    )
    session.add(event)
    return event


def to_response(request: PriorAuthRequest) -> RequestResponse:
    return RequestResponse(
        id=request.id,
        patient_id=request.patient_id,
        practice_id=request.practice_id,
        submitted_by_user_id=request.submitted_by_user_id,
        diagnosis_icd10=request.diagnosis_icd10,
        date_of_service=request.date_of_service,
        clinical_note=request.clinical_note,
        status=request.status,
        outcome=derive_outcome(request),
        claimed_by_user_id=request.claimed_by_user_id,
        decided_by_user_id=request.decided_by_user_id,
        decided_at=request.decided_at,
        procedures=[
            ProcedureResponse(
                id=p.id, code=p.code, units=p.units, status=p.status, denial_reason=p.denial_reason
            )
            for p in request.procedures
        ],
        created_at=request.created_at,
        updated_at=request.updated_at,
    )


def to_queue_item(request: PriorAuthRequest) -> RequestQueueItem:
    """Queue view: everything the full view has except the clinical note."""
    full = to_response(request)
    return RequestQueueItem(**full.model_dump(exclude={"clinical_note"}))


def to_member_view(request: PriorAuthRequest) -> RequestMemberView:
    """What a member sees: their request and whether each procedure was
    approved. No clinical note, no denial reasons, no actor IDs."""
    return RequestMemberView(
        id=request.id,
        patient_id=request.patient_id,
        date_of_service=request.date_of_service,
        diagnosis_icd10=request.diagnosis_icd10,
        status=request.status,
        outcome=derive_outcome(request),
        procedures=[
            ProcedureMemberView(code=p.code, units=p.units, status=p.status)
            for p in request.procedures
        ],
        created_at=request.created_at,
    )
