"""Domain errors and their HTTP mapping.

Every error the API returns — auth failures, schema failures, domain
failures — carries the same envelope::

    {"error": {"code": "...", "message": "..."}}

Validation failures add an ``errors`` list, each item with ``field``,
``code``, ``message`` and ``fix``. A partner implementing from the docs
should never have to parse three different shapes depending on which
layer rejected the call.

A submission can fail for several independent reasons at once (bad code
*and* a date out of range), so ``ValidationErrors`` carries the whole
list and the office sees all of it in one round trip instead of fixing
one thing, resubmitting, and finding the next.
"""

import json

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from . import clock
from .database import session_from_app
from .models import SubmissionAttempt, User
from .schemas import ErrorEnvelope

# Shared OpenAPI error documentation: every route declares the errors
# it can return, in the one documented envelope.
ERROR_RESPONSES: dict[int, dict] = {
    401: {"model": ErrorEnvelope, "description": "Missing or invalid bearer token."},
    403: {"model": ErrorEnvelope, "description": "The caller may not perform this action."},
    404: {"model": ErrorEnvelope, "description": "The resource does not exist or is not visible to the caller."},
    409: {"model": ErrorEnvelope, "description": "State conflict — e.g. already claimed or already decided."},
    422: {"model": ErrorEnvelope, "description": "Validation failed; see error.errors for the field-level list."},
}


class ApiError(Exception):
    """A single domain error: one status, one code, one message."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class ValidationErrors(Exception):
    """A submission failed validation on one or more fields.

    Each error is a dict with ``field``, ``code``, ``message`` and
    ``fix``: the ``fix`` is the actionable part — it tells the office
    exactly what to change.
    """

    def __init__(self, errors: list[dict]):
        super().__init__(f"Submission rejected: {len(errors)} error(s)")
        self.errors = errors


def _envelope(code: str, message: str, errors: list[dict] | None = None) -> dict:
    body: dict = {"error": {"code": code, "message": message}}
    if errors is not None:
        body["error"]["errors"] = errors
    return body


def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=_envelope(exc.code, exc.message),
    )


def validation_error_handler(request: Request, exc: ValidationErrors) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=_envelope(
            "SUBMISSION_REJECTED",
            "This submission was rejected. Fix the errors below and resubmit.",
            errors=exc.errors,
        ),
    )


_HTTP_CODE_BY_STATUS = {
    status.HTTP_400_BAD_REQUEST: "BAD_REQUEST",
    status.HTTP_401_UNAUTHORIZED: "UNAUTHORIZED",
    status.HTTP_403_FORBIDDEN: "FORBIDDEN",
    status.HTTP_404_NOT_FOUND: "NOT_FOUND",
    status.HTTP_405_METHOD_NOT_ALLOWED: "METHOD_NOT_ALLOWED",
    status.HTTP_409_CONFLICT: "CONFLICT",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "VALIDATION_FAILED",
}


def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Auth failures (401/403 from ``auth.py``) and routing failures in
    the same envelope as everything else."""
    detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    code = _HTTP_CODE_BY_STATUS.get(exc.status_code, "HTTP_ERROR")
    return JSONResponse(
        status_code=exc.status_code,
        content=_envelope(code, detail),
    )


def _map_pydantic_error(err: dict) -> dict:
    """One Pydantic error -> one ``field``/``code``/``message``/``fix``."""
    loc = [str(p) for p in err.get("loc", ()) if p != "body"]
    field = ".".join(loc)
    err_type = err.get("type", "")
    msg = err.get("msg", "")
    ctx = err.get("ctx", {}) or {}
    if err_type == "missing":
        return {
            "field": field,
            "code": "MISSING_FIELD",
            "message": f"'{field}' is required.",
            "fix": f"Provide a value for '{field}'.",
        }
    if err_type == "extra_forbidden":
        return {
            "field": field,
            "code": "UNKNOWN_FIELD",
            "message": f"'{field}' is not a recognised field.",
            "fix": f"Remove the unknown field '{field}' — it may be a typo.",
        }
    if err_type == "string_too_long":
        limit = ctx.get("max_length", "?")
        return {
            "field": field,
            "code": "TOO_LONG",
            "message": f"'{field}' is longer than the {limit}-character limit.",
            "fix": f"Shorten '{field}' to {limit} characters or fewer.",
        }
    if err_type in ("too_short", "list_too_short"):
        return {
            "field": field,
            "code": "TOO_FEW_ITEMS",
            "message": f"'{field}' has too few items.",
            "fix": "Send at least one procedure.",
        }
    if err_type in ("too_long", "list_too_long"):
        return {
            "field": field,
            "code": "TOO_MANY_ITEMS",
            "message": f"'{field}' has too many items.",
            "fix": "Send at most 20 procedures in one request.",
        }
    if err_type == "enum":
        expected = ctx.get("expected", [])
        return {
            "field": field,
            "code": "INVALID_VALUE",
            "message": f"'{field}': {msg}",
            "fix": f"Use one of: {', '.join(str(e) for e in expected)}."
            if expected
            else "Check the field and resubmit.",
        }
    if err_type in ("int_type", "string_type", "bool_type", "date_type", "datetime_type"):
        return {
            "field": field,
            "code": "INVALID_TYPE",
            "message": f"'{field}': {msg}",
            "fix": f"Check the type of '{field}' and resubmit.",
        }
    if err_type == "json_invalid":
        return {
            "field": "",
            "code": "INVALID_JSON",
            "message": "The request body is not valid JSON.",
            "fix": "Send a valid JSON object.",
        }
    return {
        "field": field,
        "code": err_type.upper().replace(".", "_") or "INVALID_VALUE",
        "message": f"'{field}': {msg}" if field else msg,
        "fix": "Check the field and resubmit.",
    }


async def request_validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Schema failures in the documented envelope — and, for a failed
    submission, recorded as a ``SubmissionAttempt`` first, so support
    can find it. A typo'd field name or a bad date format is the most
    common "my submission didn't go through" call, and it used to leave
    no trace at all."""
    errors = [_map_pydantic_error(e) for e in exc.errors()]
    if request.method == "POST" and request.url.path == "/requests":
        await _record_schema_rejection(request, errors)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=_envelope(
            "SUBMISSION_REJECTED",
            "This submission was rejected. Fix the errors below and resubmit.",
            errors=errors,
        ),
    )


async def _record_schema_rejection(request: Request, errors: list[dict]) -> None:
    """Best-effort: write the failed attempt to the support table. A
    failure here must never break the error response itself."""
    try:
        body = await request.body()
        try:
            payload = json.loads(body) if body else {}
        except (ValueError, TypeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        with session_from_app(request.app) as session:
            practice_id = None
            submitted_by = None
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
                user_id = token.split(":", 1)[0] if ":" in token else token
                user = session.get(User, user_id) if user_id else None
                if user is not None and user.role == "provider_office":
                    practice_id = user.practice_id
                    submitted_by = user.id
            patient_id = payload.get("patient_id")
            session.add(
                SubmissionAttempt(
                    practice_id=practice_id,
                    submitted_by_user_id=submitted_by,
                    patient_id=patient_id if isinstance(patient_id, str) else None,
                    payload=payload,
                    outcome="rejected",
                    errors=errors,
                    created_at=clock.now_utc(),
                )
            )
            session.commit()
    except Exception:
        # Recording is best-effort; the 422 response still goes out.
        pass


def not_found(what: str) -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", f"{what} not found")


def forbidden(message: str, code: str = "FORBIDDEN") -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, code, message)


def conflict(message: str, code: str = "CONFLICT") -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, message)
