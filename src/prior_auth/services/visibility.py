"""Who sees what.

The rules, straight from the UM team:

* Members see their own requests — and only whether each procedure was
  approved. Clinical notes and reviewer reasoning are internal; a member
  must never see them. (Enforced in the serializer, not just the router:
  the member view physically cannot carry those fields.)
* Offices see the requests they submitted — including the denial reason,
  because that is the actionable feedback they need to fix and resubmit.
* Reviewers see the queue and the requests they claimed — except the
  requests of patients they treat. The conflict rule applies to
  *reading* a case, not just to clicking "claim": a treating reviewer
  must never see the patient's clinical note or audit trail.
* Admins see everything.
* A request that exists but is not visible to the caller returns 404,
  not 403. A 403 would confirm the request exists; a caller must not
  be able to enumerate request IDs by watching the status code.

Visibility is decided in one place (here), not scattered across
routers, so a new role or a new endpoint can't quietly widen access.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import not_found
from ..models import PriorAuthRequest, ReviewerPatient, User


def _treated_patients(session: Session, reviewer_id: str):
    """Subquery of patient IDs this reviewer treats."""
    return select(ReviewerPatient.patient_id).where(
        ReviewerPatient.reviewer_user_id == reviewer_id
    )


def visible_request_ids(session: Session, user: User) -> set[str] | None:
    """The request IDs this user may see, or ``None`` for "all of them"
    (admins)."""
    if user.role == "admin":
        return None
    if user.role == "member":
        rows = session.execute(
            select(PriorAuthRequest.id).where(PriorAuthRequest.patient_id == user.patient_id)
        ).scalars()
        return set(rows)
    if user.role == "provider_office":
        rows = session.execute(
            select(PriorAuthRequest.id).where(PriorAuthRequest.practice_id == user.practice_id)
        ).scalars()
        return set(rows)
    if user.role == "reviewer":
        rows = session.execute(
            select(PriorAuthRequest.id).where(
                (
                    (PriorAuthRequest.claimed_by_user_id == user.id)
                    | (PriorAuthRequest.status == "submitted")
                )
                & PriorAuthRequest.patient_id.not_in(_treated_patients(session, user.id))
            )
        ).scalars()
        return set(rows)
    return set()


def assert_can_view(session: Session, user: User, request: PriorAuthRequest) -> None:
    allowed = visible_request_ids(session, user)
    if allowed is not None and request.id not in allowed:
        # 404, not 403 — see the module docstring.
        raise not_found(f"Prior authorization request '{request.id}'")


def assert_can_view_audit(session: Session, user: User, request: PriorAuthRequest) -> None:
    """Audit trails are internal. Members never see them (they contain
    reviewer identities and internal reasoning). Everyone else follows
    the same visibility as the request itself."""
    if user.role == "member":
        raise not_found(f"Audit trail for request '{request.id}'")
    assert_can_view(session, user, request)


def scoped_requests(
    session: Session, user: User, status: str | None = None, limit: int = 50, offset: int = 0
) -> list[PriorAuthRequest]:
    """All requests this user may list, oldest first. IDs are ULIDs, so
    ordering by ``(created_at, id)`` is stable even when several rows
    share a timestamp."""
    allowed = visible_request_ids(session, user)
    query = select(PriorAuthRequest).order_by(PriorAuthRequest.created_at, PriorAuthRequest.id)
    if allowed is not None:
        if not allowed:
            return []
        query = query.where(PriorAuthRequest.id.in_(allowed))
    if status is not None:
        query = query.where(PriorAuthRequest.status == status)
    query = query.limit(limit).offset(offset)
    return list(session.execute(query).scalars())
