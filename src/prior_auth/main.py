"""Oxbridge Health — Prior Authorization API.

A provider office submits a request, a reviewer claims it from the
queue and decides each procedure, and every step lands in an immutable
audit trail. Members see their own requests and whether each procedure
was approved — never the clinical note or the reviewer's reasoning.

Authentication is a fake token (see ``auth.py``)::

    Authorization: Bearer <user_id>:<role>

for example ``Bearer office-harbor:provider_office``. The user ID must
exist in the database and the role in the token must match the role
stored for that user. **This is challenge-only auth**: the token is
plain text, every seeded token is printed in the README, and anyone
holding one can impersonate that user. Do not deploy this scheme
anywhere real — replace it with signed JWTs or opaque server-side
tokens first (see README, "Security: what must change before real
use").

Every error, from any layer, uses one envelope::

    {"error": {"code": "...", "message": "..."}}

Validation failures add ``error.errors`` — a list of ``field`` /
``code`` / ``message`` / ``fix`` items. The ``GET /requests`` list
returns the full shape for offices, reviewers and admins, and the
member shape (no note, no denial reasons, no actor IDs) for members.

Interactive docs live at ``/docs`` (Swagger UI) and ``/redoc``.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.exceptions import HTTPException

from .database import engine, session_from_app
from .errors import (
    ApiError,
    ValidationErrors,
    api_error_handler,
    http_exception_handler,
    request_validation_error_handler,
    validation_error_handler,
)
from .models import Base, User
from .routers import admin, queue, requests, support

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    with session_from_app(app) as session:
        user_count = len(list(session.execute(select(User.id)).scalars()))
        if user_count == 0:
            logger.warning(
                "No users in the database — every token will return 401 "
                "until scripts/seed.py has been run once."
            )
    yield


app = FastAPI(
    title="Oxbridge Health — Prior Authorization API",
    description=__doc__,
    version="0.1.0",
    contact={"name": "Oxbridge Health Engineering"},
    license_info={"name": "MIT"},
    lifespan=lifespan,
)

app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(ValidationErrors, validation_error_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, request_validation_error_handler)

app.include_router(requests.router)
app.include_router(queue.router)
app.include_router(admin.router)
app.include_router(support.router)


@app.get("/health", tags=["health"])
def health() -> dict:
    """Liveness: the process is up. It says nothing about the database."""
    return {"status": "ok"}


@app.get("/ready", tags=["health"])
def ready() -> JSONResponse:
    """Readiness: can we reach the database, and has it been seeded?
    A fresh boot with no users answers 503 — every token would 401
    until ``scripts/seed.py`` runs once."""
    try:
        with session_from_app(app) as session:
            session.execute(select(1))
            user_count = len(list(session.execute(select(User.id)).scalars()))
    except Exception as exc:  # noqa: BLE001 — readiness must report, not crash
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unreachable", "detail": str(exc)},
        )
    if user_count == 0:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "database": "ok",
                "seeded_users": 0,
                "detail": "Database is reachable but has no users — run scripts/seed.py.",
            },
        )
    return JSONResponse(
        status_code=200,
        content={"status": "ready", "database": "ok", "seeded_users": user_count},
    )
