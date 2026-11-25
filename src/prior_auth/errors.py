"""Domain errors and their HTTP mapping.

Every error the API returns carries a machine-readable ``code`` plus a
human-readable ``message`` that says what to do about it. Validation
failures are special: a submission can fail for several independent
reasons at once (bad code *and* a date out of range), so
``ValidationErrors`` carries the whole list and the office sees all of
it in one round trip instead of fixing one thing, resubmitting, and
finding the next.
"""

from fastapi import Request, status
from fastapi.responses import JSONResponse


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


def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
    )


def validation_error_handler(request: Request, exc: ValidationErrors) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "error": {
                "code": "SUBMISSION_REJECTED",
                "message": "This submission was rejected. Fix the errors below and resubmit.",
                "errors": exc.errors,
            }
        },
    )


def not_found(what: str) -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", f"{what} not found")


def forbidden(message: str, code: str = "FORBIDDEN") -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, code, message)


def conflict(message: str, code: str = "CONFLICT") -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, message)
