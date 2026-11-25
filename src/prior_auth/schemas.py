"""Pydantic schemas: what goes in and what comes out.

Three response shapes exist for a single request, because three
audiences see different things (see the challenge README, "Who sees
what"):

* ``RequestResponse`` — the full internal view (admins, the assigned
  reviewer, the submitting office). Clinical note and denial reasons
  included; the office needs the denial reason to know what to fix.
* ``RequestMemberView`` — what a member sees: their request and whether
  each procedure was approved. No clinical note, no denial reasons, no
  internal actor IDs. Ever.
* The queue serializer (``RequestQueueItem``) is the full view minus the
  clinical note: a reviewer browsing the queue must not be able to read
  a patient's clinical note for a case they will never be allowed to
  claim (see the conflict rule in ``services/visibility.py``).

Request bodies are deliberately strict: unknown fields are rejected
(``extra="forbid"``), so a typo'd field name fails loudly instead of
being silently ignored. Numbers are strict too — ``units: true`` or
``units: "1"`` is rejected rather than coerced to 1.
"""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt


class ProcedureInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        ...,
        description="CPT code (5 digits, e.g. 70553) or HCPCS code (one letter + 4 digits, e.g. J1100).",
        examples=["70553"],
    )
    units: StrictInt = Field(..., description="Number of units requested. Must be at least 1.", examples=[1])
    units_confirmed: StrictBool = Field(
        False,
        description=(
            "Set to true only if you have double-checked a units value over 30. "
            "Requests over 30 units are rejected unless this is set, because that "
            "is almost always a typo."
        ),
    )


class SubmitRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_id: str = Field(..., examples=["p-001"])
    procedures: list[ProcedureInput] = Field(..., min_length=1, max_length=20)
    diagnosis_icd10: str = Field(
        ...,
        description="Exactly one ICD-10 diagnosis code, e.g. M54.5.",
        examples=["M54.5"],
    )
    date_of_service: date = Field(
        ...,
        description="Planned date of service. Must be today or later, and no more than a year out.",
        examples=["2026-12-15"],
    )
    clinical_note: str | None = Field(
        None,
        max_length=2000,
        description="Optional clinical note. Internal only: members never see it.",
        examples=["Patient has failed 6 weeks of physical therapy."],
    )


class ProcedureDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    procedure_id: str
    decision: str = Field(..., description="'approved' or 'denied' (case-insensitive).")
    denial_reason: str | None = Field(
        None,
        max_length=500,
        description="Required when denying. This is the reason the office sees.",
    )


class DecideRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decisions: list[ProcedureDecisionInput] = Field(
        ...,
        min_length=1,
        description="One decision per procedure on the request, submitted all at once.",
    )


class ReassignInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_id: str = Field(..., description="User ID of the reviewer to hand the request to.")


class ProcedureResponse(BaseModel):
    id: str
    code: str
    units: int
    status: str
    denial_reason: str | None = None


class ProcedureMemberView(BaseModel):
    code: str
    units: int
    # "pending" / "approved" / "denied" — no reason attached.
    status: str


class RequestResponse(BaseModel):
    id: str
    patient_id: str
    practice_id: str
    submitted_by_user_id: str
    diagnosis_icd10: str
    date_of_service: date
    clinical_note: str | None = None
    status: str
    outcome: str = Field(
        ...,
        description="Derived from the procedures: 'pending', 'approved', 'partially_approved' or 'denied'.",
    )
    claimed_by_user_id: str | None = None
    decided_by_user_id: str | None = None
    decided_at: datetime | None = None
    procedures: list[ProcedureResponse]
    created_at: datetime
    updated_at: datetime


class RequestQueueItem(BaseModel):
    """What a reviewer sees in the queue: the full view minus the clinical
    note. The note is only visible once a reviewer has claimed the case
    (and only if they don't treat that patient)."""

    id: str
    patient_id: str
    practice_id: str
    submitted_by_user_id: str
    diagnosis_icd10: str
    date_of_service: date
    status: str
    outcome: str
    claimed_by_user_id: str | None = None
    decided_by_user_id: str | None = None
    decided_at: datetime | None = None
    procedures: list[ProcedureResponse]
    created_at: datetime
    updated_at: datetime


class RequestMemberView(BaseModel):
    id: str
    patient_id: str
    date_of_service: date
    diagnosis_icd10: str
    status: str
    outcome: str
    procedures: list[ProcedureMemberView]
    created_at: datetime


class AuditEventResponse(BaseModel):
    id: str
    request_id: str
    actor_user_id: str
    action: str
    details: dict
    created_at: datetime


class SubmissionAttemptResponse(BaseModel):
    id: str
    practice_id: str | None = None
    submitted_by_user_id: str | None = None
    patient_id: str | None = None
    payload: dict
    outcome: str
    errors: list
    request_id: str | None = None
    created_at: datetime


class ReviewerWorkloadResponse(BaseModel):
    reviewer_id: str
    reviewer_name: str
    open_claimed_requests: int


class ErrorBody(BaseModel):
    code: str
    message: str
    errors: list[dict] | None = None


class ErrorEnvelope(BaseModel):
    """The one error shape every endpoint returns, whatever the cause:
    ``{"error": {"code", "message", "errors"?}}``."""

    error: ErrorBody
