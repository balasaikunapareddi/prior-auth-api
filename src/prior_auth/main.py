"""Oxbridge Health — Prior Authorization API.

A provider office submits a request, a reviewer claims it from the
queue and decides each procedure, and every step lands in an immutable
audit trail. Members see their own requests and whether each procedure
was approved — never the clinical note or the reviewer's reasoning.

Authentication is a fake token (see ``auth.py``)::
    Authorization: Bearer <user_id>:<role>

Interactive docs live at ``/docs`` (Swagger UI) and ``/redoc``.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from .database import engine
from .errors import ApiError, ValidationErrors, api_error_handler, validation_error_handler
from .models import Base
from .routers import admin, queue, requests, support


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="Oxbridge Health — Prior Authorization API",
    description=(
        "Provider offices submit prior authorization requests, reviewers decide "
        "them procedure by procedure, and every step is written to an immutable "
        "audit trail. Built for the Oxbridge Health engineering challenge."
    ),
    version="0.1.0",
    contact={"name": "Oxbridge Health Engineering"},
    license_info={"name": "MIT"},
    lifespan=lifespan,
)

app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(ValidationErrors, validation_error_handler)

app.include_router(requests.router)
app.include_router(queue.router)
app.include_router(admin.router)
app.include_router(support.router)


@app.get("/health", tags=["health"])
def health() -> dict:
    return {"status": "ok"}
