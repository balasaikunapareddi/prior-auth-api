"""Request endpoints: submit, list, read, and read the audit trail.

Visibility is enforced twice, on purpose: the service layer decides
*which* requests a caller may see, and the serializers decide *what
fields* they see. A member asking for a request they don't own gets a
404 (not a 403 — we don't confirm the request exists), and a member
asking for their own request gets the member view, which physically
cannot contain a clinical note or a denial reason.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_role
from ..database import get_session
from ..errors import not_found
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


@router.post("/requests", response_model=RequestResponse, status_code=201)
def submit_request(
    payload: SubmitRequestInput,
    user: User = Depends(require_role("provider_office")),
    session: Session = Depends(get_session),
):
    """Submit a prior authorization request (provider offices only)."""
    request = submissions.submit_request(session, user, payload)
    return to_response(request)


@router.get("/requests", response_model=list[RequestResponse | RequestMemberView])
def list_requests(
    status: str | None = None,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """List requests visible to the caller. Members get the member view."""
    requests = visibility.scoped_requests(session, user, status=status)
    if user.role == "member":
        return [to_member_view(r) for r in requests]
    return [to_response(r) for r in requests]


@router.get("/requests/{request_id}", response_model=RequestResponse | RequestMemberView)
def get_request(
    request_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Read one request. Members get the member view."""
    request = get_request_or_404(session, request_id)
    visibility.assert_can_view(session, user, request)
    if user.role == "member":
        return to_member_view(request)
    return to_response(request)


@router.get("/requests/{request_id}/audit", response_model=list[AuditEventResponse])
def get_audit(
    request_id: str,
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
        .order_by(AuditEvent.created_at)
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
