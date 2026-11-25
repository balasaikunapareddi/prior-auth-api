"""Who sees what.

The rules, straight from the UM team:

* Members see their own requests — and only whether each procedure was
  approved. Clinical notes and reviewer reasoning are internal; a member
  must never see them. (Enforced in the serializer, not just the router:
  the member view physically cannot carry those fields.)
* Offices see the requests they submitted — including the denial reason,
  because that is the actionable feedback they need to fix and resubmit.
* Reviewers see the queue and the requests they claimed.
* Admins see everything.

Visibility is decided in one place (here), not scattered across
routers, so a new role or a new endpoint can't quietly widen access.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import forbidden
from ..models import PriorAuthRequest, User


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
                (PriorAuthRequest.claimed_by_user_id == user.id)
                | (PriorAuthRequest.status == "submitted")
            )
        ).scalars()
        return set(rows)
    return set()


def assert_can_view(session: Session, user: User, request: PriorAuthRequest) -> None:
    allowed = visible_request_ids(session, user)
    if allowed is not None and request.id not in allowed:
        raise forbidden("You may not view this request.", code="NOT_VISIBLE_TO_YOU")


def assert_can_view_audit(session: Session, user: User, request: PriorAuthRequest) -> None:
    """Audit trails are internal. Members never see them (they contain
    reviewer identities and internal reasoning). Everyone else follows
    the same visibility as the request itself."""
    if user.role == "member":
        raise forbidden("Members may not view audit trails.", code="NOT_VISIBLE_TO_YOU")
    assert_can_view(session, user, request)


def scoped_requests(session: Session, user: User, status: str | None = None) -> list[PriorAuthRequest]:
    """All requests this user may list, oldest first."""
    allowed = visible_request_ids(session, user)
    query = select(PriorAuthRequest).order_by(PriorAuthRequest.created_at)
    if allowed is not None:
        if not allowed:
            return []
        query = query.where(PriorAuthRequest.id.in_(allowed))
    if status is not None:
        query = query.where(PriorAuthRequest.status == status)
    return list(session.execute(query).scalars())
