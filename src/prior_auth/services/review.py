"""The review workflow: queue, claim, reassign, decide.

The rules, straight from the UM team:

* A reviewer picks a request up from the queue. Once claimed, it's
  theirs until they decide it or an admin hands it to someone else.
* A reviewer must never review a patient they treat. The check runs on
  both claim and reassign — an admin can't accidentally (or deliberately)
  hand a conflicted request to a reviewer either.
* Decisions are per procedure, submitted for the whole request at once.
  A denial needs a reason. Decisions are final: once a request is
  decided, no further decision is accepted.
* Every step writes an audit event with the actor and the details. A
  decision event records the full per-procedure outcome, so an auditor
  can see exactly who approved what without reconstructing it.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..errors import ApiError, conflict, forbidden, not_found
from ..models import PriorAuthRequest, Procedure, ReviewerPatient, User
from ..schemas import DecideRequestInput
from .helpers import record_audit, touch


def reviewer_treats_patient(session: Session, reviewer_id: str, patient_id: str) -> bool:
    row = session.execute(
        select(ReviewerPatient).where(
            ReviewerPatient.reviewer_user_id == reviewer_id,
            ReviewerPatient.patient_id == patient_id,
        )
    ).scalar_one_or_none()
    return row is not None


def get_request_or_404(session: Session, request_id: str) -> PriorAuthRequest:
    request = session.get(PriorAuthRequest, request_id)
    if request is None:
        raise not_found(f"Prior authorization request '{request_id}'")
    return request


def list_queue(session: Session) -> list[PriorAuthRequest]:
    """Unclaimed submitted requests, oldest first — the work waiting for
    someone to pick it up."""
    return list(
        session.execute(
            select(PriorAuthRequest)
            .where(PriorAuthRequest.status == "submitted")
            .order_by(PriorAuthRequest.created_at)
        ).scalars()
    )


def claim_request(session: Session, user: User, request_id: str) -> PriorAuthRequest:
    request = get_request_or_404(session, request_id)
    if request.status == "decided":
        raise conflict("This request has already been decided.", code="ALREADY_DECIDED")
    if request.status == "claimed":
        raise conflict(
            f"This request is already claimed by reviewer '{request.claimed_by_user_id}'.",
            code="ALREADY_CLAIMED",
        )
    if reviewer_treats_patient(session, user.id, request.patient_id):
        raise forbidden(
            "You treat this patient, so you must never review their request. "
            "Leave it in the queue for another reviewer.",
            code="REVIEWER_TREATS_PATIENT",
        )
    request.status = "claimed"
    request.claimed_by_user_id = user.id
    touch(request)
    record_audit(
        session,
        request.id,
        user.id,
        "claimed",
        {"from_status": "submitted", "to_status": "claimed"},
    )
    session.commit()
    session.refresh(request)
    return request


def reassign_request(session: Session, admin: User, request_id: str, reviewer_id: str) -> PriorAuthRequest:
    request = get_request_or_404(session, request_id)
    if request.status == "decided":
        raise conflict("This request has already been decided.", code="ALREADY_DECIDED")
    target = session.get(User, reviewer_id)
    if target is None or target.role != "reviewer":
        raise ApiError(422, "NOT_A_REVIEWER", f"'{reviewer_id}' is not a reviewer.")
    if reviewer_treats_patient(session, reviewer_id, request.patient_id):
        raise forbidden(
            f"Reviewer '{reviewer_id}' treats this patient and must never review their request.",
            code="REVIEWER_TREATS_PATIENT",
        )
    previous = request.claimed_by_user_id
    request.status = "claimed"
    request.claimed_by_user_id = reviewer_id
    touch(request)
    record_audit(
        session,
        request.id,
        admin.id,
        "reassigned",
        {"from_reviewer": previous, "to_reviewer": reviewer_id, "to_status": "claimed"},
    )
    session.commit()
    session.refresh(request)
    return request


def decide_request(
    session: Session, user: User, request_id: str, payload: DecideRequestInput
) -> PriorAuthRequest:
    request = get_request_or_404(session, request_id)
    if request.status == "decided":
        raise conflict(
            "This request has already been decided. Decisions are final; "
            "appeals are a separate process.",
            code="ALREADY_DECIDED",
        )
    if request.status != "claimed" or request.claimed_by_user_id != user.id:
        raise forbidden(
            "Only the reviewer who claimed this request can decide it.",
            code="NOT_THE_CLAIMING_REVIEWER",
        )

    by_id = {p.id: p for p in request.procedures}
    seen: set[str] = set()
    for d in payload.decisions:
        if d.procedure_id in seen:
            raise ApiError(
                422, "DUPLICATE_DECISION", f"Procedure '{d.procedure_id}' has two decisions."
            )
        seen.add(d.procedure_id)
        if d.procedure_id not in by_id:
            raise ApiError(
                422,
                "UNKNOWN_PROCEDURE",
                f"Procedure '{d.procedure_id}' is not part of this request.",
            )
        if d.decision not in ("approved", "denied"):
            raise ApiError(
                422,
                "INVALID_DECISION",
                f"Decision must be 'approved' or 'denied', got '{d.decision}'.",
            )
        if d.decision == "denied" and not (d.denial_reason and d.denial_reason.strip()):
            raise ApiError(
                422,
                "DENIAL_REASON_REQUIRED",
                f"A denial for procedure '{d.procedure_id}' needs a reason.",
            )
        if d.decision == "approved" and d.denial_reason:
            raise ApiError(
                422,
                "REASON_ON_APPROVAL",
                f"Procedure '{d.procedure_id}' was approved, so it must not carry a denial reason.",
            )

    missing = set(by_id) - seen
    if missing:
        raise ApiError(
            422,
            "MISSING_DECISIONS",
            "Decisions must cover every procedure on the request. Missing: "
            + ", ".join(sorted(missing)),
        )

    for d in payload.decisions:
        proc = by_id[d.procedure_id]
        proc.status = d.decision
        proc.denial_reason = d.denial_reason.strip() if d.denial_reason else None

    request.status = "decided"
    request.decided_by_user_id = user.id
    request.decided_at = clock.now_utc()
    touch(request)
    record_audit(
        session,
        request.id,
        user.id,
        "decided",
        {
            "from_status": "claimed",
            "to_status": "decided",
            "decisions": [
                {
                    "procedure_id": d.procedure_id,
                    "code": by_id[d.procedure_id].code,
                    "decision": d.decision,
                    "denial_reason": d.denial_reason,
                }
                for d in payload.decisions
            ],
        },
    )
    session.commit()
    session.refresh(request)
    return request


def reviewer_workload(session: Session) -> list[dict]:
    """Wishlist item: how many open requests each reviewer is carrying.

    "Open" means claimed and not yet decided — the work sitting on
    someone's desk right now.
    """
    reviewers = list(
        session.execute(select(User).where(User.role == "reviewer").order_by(User.full_name)).scalars()
    )
    result = []
    for reviewer in reviewers:
        open_count = session.execute(
            select(PriorAuthRequest).where(
                PriorAuthRequest.claimed_by_user_id == reviewer.id,
                PriorAuthRequest.status == "claimed",
            )
        ).scalars()
        result.append(
            {
                "reviewer_id": reviewer.id,
                "reviewer_name": reviewer.full_name,
                "open_claimed_requests": len(list(open_count)),
            }
        )
    return result
