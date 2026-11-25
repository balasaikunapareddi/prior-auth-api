"""Reviewer endpoints: the queue, claim, and decide."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..auth import require_role
from ..database import get_session
from ..models import User
from ..schemas import DecideRequestInput, RequestResponse
from ..services import review
from ..services.helpers import to_response

router = APIRouter(tags=["review"])


@router.get("/queue", response_model=list[RequestResponse])
def get_queue(
    user: User = Depends(require_role("reviewer")),
    session: Session = Depends(get_session),
):
    """Unclaimed submitted requests, oldest first."""
    return [to_response(r) for r in review.list_queue(session)]


@router.post("/requests/{request_id}/claim", response_model=RequestResponse)
def claim(
    request_id: str,
    user: User = Depends(require_role("reviewer")),
    session: Session = Depends(get_session),
):
    """Pick a request up from the queue. It's yours until you decide it
    or an admin hands it to someone else."""
    request = review.claim_request(session, user, request_id)
    return to_response(request)


@router.post("/requests/{request_id}/decision", response_model=RequestResponse)
def decide(
    request_id: str,
    payload: DecideRequestInput,
    user: User = Depends(require_role("reviewer")),
    session: Session = Depends(get_session),
):
    """Submit per-procedure decisions for the whole request at once.
    Decisions are final."""
    request = review.decide_request(session, user, request_id, payload)
    return to_response(request)
