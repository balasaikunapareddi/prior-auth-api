"""Request endpoints: submit, list, read, and read the audit trail.

Visibility is enforced twice, on purpose: the service layer decides
*which* requests a caller may see, and the serializers decide *what
fields* they see. A member asking for a request they don't own gets a
404 (not a 403 — we don't confirm the request exists), and a member
asking for their own request gets the member view, which physically
cannot contain a clinical note or a denial reason.

Response shapes: offices, reviewers and admins get the full
``RequestResponse``; members get ``RequestMemberView`` (their request,
the diagnosis, and whether each procedure was approved — no note, no
denial reasons, no actor IDs). The OpenAPI schema shows both shapes
as an ``anyOf``; the role decides which one you get.
"""

from enum import Enum

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_role
from ..database import get_session
from ..errors import ERROR_RESPONSES, not_found
from ..models import AuditEvent, PriorAuthRequest, User
from ..schemas import (
    AuditEventResponse,
    RequestMemberView,
    RequestResponse,
    SubmitRequestInput,
)
from ..services import submissions, visibility
from ..services.helpers import to_member_view, to_response
from ..services.review import get_request_or_404

router = APIRouter(tags=["requests"])


class RequestStatus(str, Enum):
    submitted = "submitted"
    claimed = "claimed"
    decided = "decided"


@router.post("/requests", response_model=RequestResponse, status_code=201, responses=ERROR_RESPONSES)
def submit_request(
    payload: SubmitRequestInput,
    user: User = Depends(require_role("provider_office")),
    session: Session = Depends(get_session),
):
    """Submit a prior authorization request (provider offices only).

    Every validation problem is returned at once, each with a ``fix``.
    The attempt is recorded even when rejected, so support can find it.
    """
    request = submissions.submit_request(session, user, payload)
    return to_response(request)


@router.get(
    "/requests",
    response_model=list[RequestResponse | RequestMemberView],
    responses=ERROR_RESPONSES,
)
def list_requests(
    status: RequestStatus | None = Query(None, description="Filter by request status."),
    limit: int = Query(50, ge=1, le=200, description="Page size (max 200)."),
    offset: int = Query(0, ge=0, description="Rows to skip."),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """List requests visible to the caller. Members get the member view
    (no note, no denial reasons, no actor IDs)."""
    requests = visibility.scoped_requests(
        session, user, status=status.value if status else None, limit=limit, offset=offset
    )
    if user.role == "member":
        return [to_member_view(r) for r in requests]
    return [to_response(r) for r in requests]


@router.get(
    "/requests/{request_id}",
    response_model=RequestResponse | RequestMemberView,
    responses=ERROR_RESPONSES,
)
def get_request(
    request_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Read one request. Members get the member view. A request you may
    not see returns 404, the same as one that doesn't exist."""
    request = get_request_or_404(session, request_id)
    visibility.assert_can_view(session, user, request)
    if user.role == "member":
        return to_member_view(request)
    return to_response(request)


@router.get(
    "/requests/{request_id}/audit",
    response_model=list[AuditEventResponse],
    responses=ERROR_RESPONSES,
)
def get_audit(
    request_id: str,
    limit: int = Query(50, ge=1, le=200, description="Page size (max 200)."),
    offset: int = Query(0, ge=0, description="Rows to skip."),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Every step taken on this request, in order. Internal only —
    members never see audit trails."""
    request = get_request_or_404(session, request_id)
    visibility.assert_can_view_audit(session, user, request)
    events = (
        session.query(AuditEvent)
        .filter(AuditEvent.request_id == request_id)
        .order_by(AuditEvent.created_at, AuditEvent.id)
        .limit(limit)
        .offset(offset)
        .all()
    )
    return [
        AuditEventResponse(
            id=e.id,
            request_id=e.request_id,
            actor_user_id=e.actor_user_id,
            action=e.action,
            details=e.details,
            created_at=e.created_at,
        )
        for e in events
    ]
