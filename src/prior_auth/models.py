"""SQLAlchemy models.

Design notes worth knowing before you change anything:

* IDs for seeded reference data (patients, practices, users) are short
  readable strings (``p-001``, ``practice-harbor``) so the seed file and
  the demo read like a story. IDs for things the API creates (requests,
  procedures, audit events, submission attempts) are ULIDs — time-ordered,
  so ordering by ``(created_at, id)`` is deterministic even when several
  rows share a timestamp (see ``ids.py``).
* ``PriorAuthRequest.status`` is deliberately coarse: ``submitted`` ->
  ``claimed`` -> ``decided``. The interesting state lives on each
  procedure (``pending`` / ``approved`` / ``denied``); the request-level
  outcome (approved / partially approved / denied) is derived from them,
  never stored twice.
* ``AuditEvent`` is append-only and enforced: SQLAlchemy event listeners
  below raise on any update or delete, and ``docs/audit_trigger.sql``
  carries the equivalent Postgres trigger for defence in depth. There is
  no endpoint that mutates audit rows.
* ``SubmissionAttempt`` records every submission try, accepted or
  rejected, with the payload and the exact errors returned. That is the
  table the support desk searches when an office calls.
* Dates of service are plain ``date`` values. "Is this date in the past?"
  is answered in the submitting practice's local timezone (see
  ``services/submissions.py``), because a date that is still today in
  Honolulu is already yesterday in Maine.
"""

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from prior_auth.ids import new_ulid


class Base(DeclarativeBase):
    pass


class Patient(Base):
    __tablename__ = "patients"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    full_name: Mapped[str] = mapped_column(String, nullable=False)
    date_of_birth: Mapped[date] = mapped_column(Date, nullable=False)

    coverages: Mapped[list["Coverage"]] = relationship(back_populates="patient")
    practices: Mapped[list["PatientPracticeLink"]] = relationship(back_populates="patient")


class Practice(Base):
    __tablename__ = "practices"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    # IANA timezone, e.g. "America/New_York", "Pacific/Honolulu".
    timezone: Mapped[str] = mapped_column(String, nullable=False)

    patients: Mapped[list["PatientPracticeLink"]] = relationship(back_populates="practice")


class PatientPracticeLink(Base):
    """Which patients a practice may submit requests for."""

    __tablename__ = "patient_practice_links"

    patient_id: Mapped[str] = mapped_column(String, ForeignKey("patients.id"), primary_key=True)
    practice_id: Mapped[str] = mapped_column(String, ForeignKey("practices.id"), primary_key=True)

    patient: Mapped["Patient"] = relationship(back_populates="practices")
    practice: Mapped["Practice"] = relationship(back_populates="patients")


class Coverage(Base):
    """A patient's coverage window. A request is only valid if the date of
    service falls inside one of these windows."""

    __tablename__ = "coverages"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_ulid)
    patient_id: Mapped[str] = mapped_column(String, ForeignKey("patients.id"), nullable=False)
    plan_name: Mapped[str] = mapped_column(String, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date] = mapped_column(Date, nullable=False)

    patient: Mapped["Patient"] = relationship(back_populates="coverages")


class User(Base):
    """A caller. Roles: member, provider_office, reviewer, admin.

    ``patient_id`` is set for member users, ``practice_id`` for
    provider-office users. Reviewers have no patient/practice link here;
    the patients they treat live in ``ReviewerPatient``.
    """

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    full_name: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    patient_id: Mapped[str | None] = mapped_column(String, ForeignKey("patients.id"))
    practice_id: Mapped[str | None] = mapped_column(String, ForeignKey("practices.id"))


class ReviewerPatient(Base):
    """Patients a reviewer also treats as a physician. A reviewer must
    never decide a request for one of these patients."""

    __tablename__ = "reviewer_patients"

    reviewer_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String, ForeignKey("patients.id"), primary_key=True)


class PriorAuthRequest(Base):
    __tablename__ = "prior_auth_requests"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_ulid)
    patient_id: Mapped[str] = mapped_column(String, ForeignKey("patients.id"), nullable=False)
    practice_id: Mapped[str] = mapped_column(String, ForeignKey("practices.id"), nullable=False)
    submitted_by_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), nullable=False)
    diagnosis_icd10: Mapped[str] = mapped_column(String, nullable=False)
    date_of_service: Mapped[date] = mapped_column(Date, nullable=False)
    clinical_note: Mapped[str | None] = mapped_column(Text)
    # submitted -> claimed -> decided
    status: Mapped[str] = mapped_column(String, nullable=False, default="submitted")
    claimed_by_user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id"))
    decided_by_user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    procedures: Mapped[list["Procedure"]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="Procedure.created_at, Procedure.id",
    )

    __table_args__ = (
        Index("ix_requests_patient", "patient_id"),
        Index("ix_requests_practice", "practice_id"),
        Index("ix_requests_status_created", "status", "created_at"),
        Index("ix_requests_claimed_by", "claimed_by_user_id"),
    )


class Procedure(Base):
    __tablename__ = "procedures"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_ulid)
    request_id: Mapped[str] = mapped_column(String, ForeignKey("prior_auth_requests.id"), nullable=False)
    code: Mapped[str] = mapped_column(String, nullable=False)  # CPT (5 digits) or HCPCS (letter + 4 digits)
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    # pending -> approved | denied
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    denial_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    request: Mapped["PriorAuthRequest"] = relationship(back_populates="procedures")


class AuditEvent(Base):
    """One row per step in a request's life. Append-only: enforced by the
    event listeners at the bottom of this module (any update or delete
    raises) and by the Postgres trigger in ``docs/audit_trigger.sql``.
    No endpoint exposes a mutation either."""

    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_ulid)
    request_id: Mapped[str] = mapped_column(String, ForeignKey("prior_auth_requests.id"), nullable=False)
    actor_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    # Free-form facts about the step, e.g. {"from_status": "submitted",
    # "to_status": "claimed"} or the per-procedure decisions.
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_audit_request", "request_id"),)


class SubmissionAttempt(Base):
    """Every submission try, accepted or rejected, with the payload the
    office sent and the errors we returned. The support desk searches
    this table when an office calls to say a submission didn't go through."""

    __tablename__ = "submission_attempts"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_ulid)
    practice_id: Mapped[str | None] = mapped_column(String, ForeignKey("practices.id"))
    submitted_by_user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id"))
    # No foreign key on patient_id, deliberately: an attempt is recorded
    # even when the patient doesn't exist — that is the most common
    # reason a submission is rejected, and a FK would make the attempt
    # itself fail to record.
    patient_id: Mapped[str | None] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    outcome: Mapped[str] = mapped_column(String, nullable=False)  # accepted | rejected
    errors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    request_id: Mapped[str | None] = mapped_column(String, ForeignKey("prior_auth_requests.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_attempts_patient_created", "patient_id", "created_at"),)


# ---------------------------------------------------------------------------
# Audit immutability, enforced at the ORM layer.
#
# Any UPDATE or DELETE of an AuditEvent raises, on every database. This is
# defence in depth alongside the Postgres trigger in
# docs/audit_trigger.sql (the trigger is what protects rows from a raw
# SQL client or a different app role; the listeners are what protects
# them from this codebase). A test in tests/test_audit.py proves both
# raise.
# ---------------------------------------------------------------------------


@event.listens_for(AuditEvent, "before_update")
def _audit_event_no_update(mapper, connection, target):  # noqa: ANN001, ANN202
    raise ValueError("audit_events is append-only: audit rows cannot be updated")


@event.listens_for(AuditEvent, "before_delete")
def _audit_event_no_delete(mapper, connection, target):  # noqa: ANN001, ANN202
    raise ValueError("audit_events is append-only: audit rows cannot be deleted")
