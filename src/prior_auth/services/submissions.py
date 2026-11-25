"""Submission validation and creation.

The rule that matters most here: when we reject a submission, the office
must be able to tell exactly what to fix. So validation collects *every*
problem in one pass and returns them all, each with a ``fix`` telling the
office what to change — instead of failing on the first error and making
them resubmit to discover the next one.

Validation order (all of it runs, so the office gets the full list):

1. Patient is available to the caller's practice. One error code
   (``PATIENT_NOT_AVAILABLE``) covers both "no such patient" and "not
   linked to your practice" — the API must not let an office probe
   which patient IDs exist.
2. At least one procedure; each code is a real CPT (5 digits) or HCPCS
   (one letter + 4 digits) shape; units are a positive integer; the
   same code must not appear twice in one submission (combine the
   units instead).
3. Units over 30 are almost always a typo. Reject unless the office
   sets ``units_confirmed`` on that procedure — the escape hatch for the
   rare case where 40 units is genuinely right.
4. Exactly one ICD-10 diagnosis, in ICD-10 shape.
5. Date of service: not in the past and not more than a calendar year
   out, judged in the practice's local timezone (Maine to Hawaii — a
   date that is still today in Honolulu is already yesterday in
   Portland).
6. The patient must have active coverage on the date of service. This
   check runs even when the date itself has an error, so the office
   gets the full picture in one round trip.

Code validation is shape-only: ``72148`` passes, ``00000`` passes
too, because there is no CPT/ICD-10 reference table in this service.
Authorizing a code that doesn't exist is a real gap — the production
version should validate against a reference table (see README,
"Decisions and assumptions").

Every attempt — accepted or rejected — is recorded in
``SubmissionAttempt`` so the support desk can find it later.
"""

import re
from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..errors import ApiError, ValidationErrors, forbidden
from ..models import Coverage, Patient, PatientPracticeLink, Practice, PriorAuthRequest, Procedure, SubmissionAttempt, User
from ..schemas import SubmitRequestInput
from .helpers import record_audit

CPT_RE = re.compile(r"^\d{5}$")
HCPCS_RE = re.compile(r"^[A-Za-z]\d{4}$")
ICD10_RE = re.compile(r"^[A-Za-z][0-9]{2}(\.[A-Za-z0-9]{1,4})?$")

MAX_UNITS_WITHOUT_CONFIRMATION = 30


def one_year_out(today: date) -> date:
    """The latest acceptable date of service: the same date next year
    (a calendar year, not 365 days — across Feb 29 a year is 366 days).
    Feb 29 clamps to Feb 28."""
    try:
        return date(today.year + 1, today.month, today.day)
    except ValueError:
        return date(today.year + 1, 2, 28)


def _err(field: str, code: str, message: str, fix: str) -> dict:
    return {"field": field, "code": code, "message": message, "fix": fix}


def validate_submission(
    session: Session, user: User, payload: SubmitRequestInput
) -> tuple[Patient, Practice, list[dict]]:
    """Run every validation rule and return (patient, practice, errors).

    Returns the errors instead of raising so the caller can record the
    attempt before raising, keeping the audit trail complete even for
    rejected submissions.
    """
    errors: list[dict] = []

    practice = session.get(Practice, user.practice_id) if user.practice_id else None
    if practice is None:
        # A provider-office user without a practice is a data problem, not
        # a validation problem — fail fast rather than pretending.
        raise ApiError(403, "NO_PRACTICE", "This provider-office user is not linked to a practice.")

    patient = session.get(Patient, payload.patient_id)
    linked = None
    if patient is not None:
        linked = session.execute(
            select(PatientPracticeLink).where(
                PatientPracticeLink.patient_id == patient.id,
                PatientPracticeLink.practice_id == practice.id,
            )
        ).scalar_one_or_none()
    if patient is None or linked is None:
        # One code for both cases, deliberately: the response must not
        # reveal whether the patient exists or is merely unlinked.
        errors.append(
            _err(
                "patient_id",
                "PATIENT_NOT_AVAILABLE",
                f"Patient '{payload.patient_id}' is not available for submission "
                f"from your practice '{practice.name}'.",
                "Check the patient ID, and ask the practice admin to confirm "
                "the patient is linked to your practice.",
            )
        )

    seen_codes: set[str] = set()
    for i, proc in enumerate(payload.procedures):
        field = f"procedures[{i}]"
        code = proc.code.strip().upper()
        if code in seen_codes:
            errors.append(
                _err(
                    f"{field}.code",
                    "DUPLICATE_PROCEDURE",
                    f"Procedure '{code}' appears twice in this submission.",
                    "Combine the units into a single line for this procedure.",
                )
            )
        seen_codes.add(code)
        if not (CPT_RE.match(code) or HCPCS_RE.match(code)):
            errors.append(
                _err(
                    f"{field}.code",
                    "INVALID_PROCEDURE_CODE",
                    f"'{proc.code}' is not a valid CPT code (5 digits) or HCPCS code (one letter + 4 digits).",
                    "Correct the code — e.g. CPT '70553' or HCPCS 'J1100'.",
                )
            )
        if proc.units < 1:
            errors.append(
                _err(
                    f"{field}.units",
                    "INVALID_UNITS",
                    f"Units must be at least 1, got {proc.units}.",
                    "Set units to 1 or more.",
                )
            )
        elif proc.units > MAX_UNITS_WITHOUT_CONFIRMATION and not proc.units_confirmed:
            errors.append(
                _err(
                    f"{field}.units",
                    "UNITS_TOO_HIGH",
                    f"{proc.units} units for '{code}' is almost always a typo "
                    f"(more than {MAX_UNITS_WITHOUT_CONFIRMATION} units for one procedure is rare).",
                    f"If {proc.units} is genuinely correct, resubmit with "
                    f"'units_confirmed': true on this procedure. Otherwise fix the units.",
                )
            )

    diagnosis = payload.diagnosis_icd10.strip()
    if not ICD10_RE.match(diagnosis):
        errors.append(
            _err(
                "diagnosis_icd10",
                "INVALID_DIAGNOSIS",
                f"'{payload.diagnosis_icd10}' is not a valid ICD-10 code "
                "(one letter, two digits, optionally a decimal and up to four characters).",
                "Send exactly one ICD-10 code, e.g. 'M54.5'.",
            )
        )

    # Date rules are judged in the practice's local timezone.
    today_local = clock.now_utc().astimezone(ZoneInfo(practice.timezone)).date()
    dos: date = payload.date_of_service
    latest = one_year_out(today_local)
    if dos < today_local:
        errors.append(
            _err(
                "date_of_service",
                "DATE_IN_PAST",
                f"Date of service {dos} is in the past (today is {today_local} "
                f"in your practice's timezone, {practice.timezone}).",
                "Procedures that already happened go through retro review, "
                "not prior authorization. Submit a future date of service.",
            )
        )
    elif dos > latest:
        errors.append(
            _err(
                "date_of_service",
                "DATE_TOO_FAR_OUT",
                f"Date of service {dos} is more than a year out "
                f"(latest accepted date is {latest}).",
                "Submit the request closer to the planned date of service.",
            )
        )

    # Coverage must be active on the date of service. This runs even
    # when the date itself has an error — the office deserves the full
    # list in one round trip, and coverage against the submitted date is
    # still meaningful information. The lookup asks "does any window
    # cover this date" (LIMIT 1), because overlapping windows — two
    # plans, a renewal overlap — are routine and must not crash the
    # submission.
    if patient is not None:
        active = session.execute(
            select(Coverage.id).where(
                Coverage.patient_id == patient.id,
                Coverage.effective_from <= dos,
                Coverage.effective_to >= dos,
            ).limit(1)
        ).scalars().first()
        if active is None:
            errors.append(
                _err(
                    "date_of_service",
                    "NO_ACTIVE_COVERAGE",
                    f"Patient '{patient.id}' has no active coverage on {dos}.",
                    "Check the patient's coverage dates, or pick a date of "
                    "service inside an active coverage window.",
                )
            )

    return patient, practice, errors


def submit_request(session: Session, user: User, payload: SubmitRequestInput) -> PriorAuthRequest:
    """Validate, record the attempt, and create the request.

    The submission attempt is recorded even when validation fails —
    that record is what support searches when an office calls.
    """
    if user.role != "provider_office":
        raise forbidden("Only a provider office can submit a prior authorization request.")

    patient, practice, errors = validate_submission(session, user, payload)

    attempt = SubmissionAttempt(
        practice_id=user.practice_id,
        submitted_by_user_id=user.id,
        patient_id=payload.patient_id,
        payload=payload.model_dump(mode="json"),
        outcome="rejected" if errors else "accepted",
        errors=errors,
        created_at=clock.now_utc(),
    )
    session.add(attempt)

    if errors:
        session.commit()
        raise ValidationErrors(errors)

    now = clock.now_utc()
    request = PriorAuthRequest(
        patient_id=payload.patient_id,
        practice_id=practice.id,
        submitted_by_user_id=user.id,
        diagnosis_icd10=payload.diagnosis_icd10.strip().upper(),
        date_of_service=payload.date_of_service,
        clinical_note=payload.clinical_note,
        status="submitted",
        created_at=now,
        updated_at=now,
    )
    session.add(request)
    session.flush()  # assigns the request id before we add procedures

    for proc in payload.procedures:
        session.add(
            Procedure(
                request_id=request.id,
                code=proc.code.strip().upper(),
                units=proc.units,
                status="pending",
                created_at=now,
            )
        )

    attempt.request_id = request.id
    record_audit(
        session,
        request.id,
        user.id,
        "submitted",
        {
            "patient_id": request.patient_id,
            "practice_id": request.practice_id,
            "procedures": [
                {"code": p.code, "units": p.units, "units_confirmed": p.units_confirmed}
                for p in payload.procedures
            ],
            "date_of_service": str(request.date_of_service),
        },
    )
    session.commit()
    session.refresh(request)
    return request
