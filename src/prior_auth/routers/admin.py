"""Admin endpoints: reassigning work and seeing reviewer load."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..auth import require_role
from ..database import get_session
from ..errors import ERROR_RESPONSES
from ..models import User
from ..schemas import ReassignInput, RequestResponse, ReviewerWorkloadResponse
from ..services import review
from ..services.helpers import to_response

router = APIRouter(tags=["admin"])


@router.post("/requests/{request_id}/reassign", response_model=RequestResponse, responses=ERROR_RESPONSES)
def reassign(
    request_id: str,
    payload: ReassignInput,
    user: User = Depends(require_role("admin")),
    session: Session = Depends(get_session),
):
    """Hand a request to a different reviewer. The new reviewer must not
    treat the patient."""
    request = review.reassign_request(session, user, request_id, payload.reviewer_id)
    return to_response(request)


@router.get("/admin/reviewers/workload", response_model=list[ReviewerWorkloadResponse], responses=ERROR_RESPONSES)
def workload(
    user: User = Depends(require_role("admin")),
    session: Session = Depends(get_session),
):
    """How many open (claimed, undecided) requests each reviewer carries."""
    return [ReviewerWorkloadResponse(**row) for row in review.reviewer_workload(session)]
