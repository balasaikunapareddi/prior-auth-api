"""Reviewer endpoints: the queue, claim, and decide."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import require_role
from ..database import get_session
from ..errors import ERROR_RESPONSES
from ..models import User
from ..schemas import DecideRequestInput, RequestQueueItem, RequestResponse
from ..services import review
from ..services.helpers import to_queue_item, to_response

router = APIRouter(tags=["review"])


@router.get("/queue", response_model=list[RequestQueueItem], responses=ERROR_RESPONSES)
def get_queue(
    limit: int = Query(50, ge=1, le=200, description="Page size (max 200)."),
    offset: int = Query(0, ge=0, description="Rows to skip."),
    user: User = Depends(require_role("reviewer")),
    session: Session = Depends(get_session),
):
    """Unclaimed submitted requests, oldest first. The queue never shows
    requests for patients this reviewer treats, and it never shows a
    clinical note — the note is visible only after claiming a case."""
    return [to_queue_item(r) for r in review.list_queue(session, user, limit=limit, offset=offset)]


@router.post(
    "/requests/{request_id}/claim", response_model=RequestResponse, responses=ERROR_RESPONSES
)
def claim(
    request_id: str,
    user: User = Depends(require_role("reviewer")),
    session: Session = Depends(get_session),
):
    """Pick a request up from the queue. It's yours until you decide it
    or an admin hands it to someone else. A reviewer who treats the
    patient gets a 403, and two reviewers racing for the same request
    get one 200 and one 409."""
    request = review.claim_request(session, user, request_id)
    return to_response(request)


@router.post(
    "/requests/{request_id}/decision", response_model=RequestResponse, responses=ERROR_RESPONSES
)
def decide(
    request_id: str,
    payload: DecideRequestInput,
    user: User = Depends(require_role("reviewer")),
    session: Session = Depends(get_session),
):
    """Submit per-procedure decisions for the whole request at once.
    Decisions are final. Decision values are case-insensitive
    ('Approved' works); a denial needs a reason."""
    request = review.decide_request(session, user, request_id, payload)
    return to_response(request)
