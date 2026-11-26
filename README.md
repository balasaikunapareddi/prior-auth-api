# Prior Authorization API — Oxbridge Health

> A prior-authorization API built to a strict spec: full validation with a fix for every error, a reviewer claim-and-decide queue, and an immutable audit trail.

## The problem

Ask any doctor's office what they hate most about their job and prior authorization will come up in the first minute. A patient needs an MRI, the health plan needs to approve it first, and the office is stuck in the middle: faxing forms, waiting on hold, and getting rejections back with no explanation of what went wrong.

This service is the backend for that flow. An office submits a request — procedures, a diagnosis, a date — a reviewer on the utilization management team picks it up and decides it, and the whole thing leaves a paper trail an auditor can follow. The boring-sounding parts are the point: a rejection that says exactly what to fix, a decision that always names who made it, and a member who can see whether their procedure was approved without ever seeing the internal notes.

## What it does

- **Offices submit requests** — one or more procedures (CPT/HCPCS + units), one ICD-10 diagnosis, a planned date of service, and an optional clinical note.
- **Validation that explains itself** — every problem is returned at once, each with a `fix` telling the office what to change. No more fix-one-thing-resubmit-find-the-next-thing.
- **Reviewers work a queue** — claim a request, decide each procedure individually (denials need a reason), submit the whole decision at once. Decisions are final.
- **Conflict rule, enforced in code** — a reviewer who treats a patient can never review that patient's request, and an admin can't hand it to them either.
- **Role-based visibility** — members see their own requests and per-procedure approvals only (no notes, no denial reasons, no internal IDs); offices see what they submitted; admins see everything.
- **An audit trail that can't be rewritten** — every step (submitted, claimed, reassigned, decided) is appended with the actor and timestamp. There is no code path that updates or deletes audit rows.
- **Support can find failed submissions** — every attempt, accepted or rejected, is recorded with the payload and the exact errors returned, searchable by patient, practice, error code, or date.

## Quick start

### Option A — Docker (PostgreSQL, the real database)

```bash
docker compose up --build
# API at http://localhost:8000, docs at http://localhost:8000/docs
```

Then seed once, as a separate step (seeding is deliberately *not*
part of container start — a start command that re-seeded could wipe
live data; see `scripts/seed.py`):

```bash
docker compose run --rm api python scripts/seed.py
```

Check readiness at `GET /ready`: it answers 503 until the database
has been seeded, so a fresh boot never silently serves 401s.

### Option B — local, no Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python scripts/seed.py
uvicorn prior_auth.main:app --reload
```

Without `DATABASE_URL` set, this uses a local SQLite file (`prior_auth.db`).
Set `DATABASE_URL` to a Postgres URL to run against Postgres instead —
the models are identical on both.

### Run the tests

```bash
pytest
```

125 tests, no Docker needed: the suite runs against an in-memory SQLite
database through the same models and the same service code. Foreign
keys are enforced in the tests (SQLite defaults them off), so the suite
catches the orphaned-row bugs Postgres would reject. The Postgres path
itself (docker-compose) is documented but not run in CI here — that is
a known gap; see "Decisions and assumptions".

### Run the one-command demo

```bash
python scripts/demo.py
```

Seeds a fresh database and walks the full flow end to end — submit,
reject a bad submission, claim, decide (approve one procedure, deny one
with a reason), check the member view, read the audit trail, and find the
rejected attempt via support search — printing PASS/FAIL per step.

## Authentication (fake, by design)

There is no sign-up or login. The identity service issues tokens
carrying a user ID and a role; here you fake one:

```
Authorization: Bearer <user_id>:<role>
```

The user must exist in the database, and the role in the token must
match the role stored for that user — an office can't promote itself to
admin by editing the token. But anyone holding a token *is* that user:
the token is plain text and every seeded token is printed below, so
this scheme proves nothing about who is calling. That is fine for the
challenge (the spec mandates fake tokens) and a ship-blocker anywhere
else. Before any non-challenge deployment, replace it with signed JWTs
(HMAC secret from the environment, `exp`/`sub`/`role` claims verified
server-side) or opaque tokens stored hashed server-side — and delete
the seeded tokens. Seeded users:

| Token | Who |
|---|---|
| `admin-1:admin` | Sam Okafor, operations admin |
| `office-harbor:provider_office` | Harbor Family Medicine (Portland, ME) |
| `office-prairie:provider_office` | Prairie View Clinic (Chicago, IL) |
| `office-aloha:provider_office` | Aloha Care Associates (Honolulu, HI) |
| `member-jordan:member` | Jordan Ellis (patient p-001) |
| `member-casey:member` | Casey Nguyen (patient p-003) |
| `reviewer-1:reviewer` | Dr. Robin Shah |
| `reviewer-2:reviewer` | Dr. Alex Chen — treats Casey Nguyen, so can never review their requests |
| `reviewer-3:reviewer` | Nurse Jamie Park |

## Trying it out

```bash
# Submit a request (Harbor office, for Jordan Ellis)
curl -X POST http://localhost:8000/requests \
  -H "Authorization: Bearer office-harbor:provider_office" \
  -H "Content-Type: application/json" \
  -d '{"patient_id": "p-001",
       "procedures": [{"code": "72148", "units": 1}],
       "diagnosis_icd10": "M54.5",
       "date_of_service": "2026-12-15",
       "clinical_note": "Low back pain, failed conservative care."}'

# See the queue, claim it, decide it
curl http://localhost:8000/queue -H "Authorization: Bearer reviewer-1:reviewer"
curl -X POST http://localhost:8000/requests/<id>/claim -H "Authorization: Bearer reviewer-1:reviewer"
curl -X POST http://localhost:8000/requests/<id>/decision \
  -H "Authorization: Bearer reviewer-1:reviewer" \
  -H "Content-Type: application/json" \
  -d '{"decisions": [{"procedure_id": "<proc-id>", "decision": "approved"}]}'

# What the member sees (approvals only — no note, no reason)
curl http://localhost:8000/requests/<id> -H "Authorization: Bearer member-jordan:member"

# The audit trail
curl http://localhost:8000/requests/<id>/audit -H "Authorization: Bearer admin-1:admin"
```

Full interactive docs: `http://localhost:8000/docs` (Swagger) and `/redoc`.

## Architecture

![Architecture](docs/architecture.png)

```
                         ┌─────────────────────┐
                         │  FastAPI routers     │
                         │  requests · queue    │
                         │  admin · support     │
                         └──────────┬──────────┘
                                    │  role checks (auth.py)
                         ┌──────────▼──────────┐
                         │  Services            │
                         │  submissions · review│
                         │  visibility · support│
                         │  (rules live here,   │
                         │   not in routers)    │
                         └──────────┬──────────┘
                                    │
                    ┌───────────────▼───────────────┐
                    │  SQLAlchemy models            │
                    │  requests · procedures ·      │
                    │  audit · attempts · coverage  │
                    └───────────────┬───────────────┘
                                    │
                    ┌───────────────▼───────────────┐
                    │  PostgreSQL (docker-compose)  │
                    │  SQLite file / memory (local  │
                    │  dev & tests — same models)   │
                    └───────────────────────────────┘
```

The layering is deliberate and the UM team changes its mind often, so
the rules live in one place each:

- **`src/prior_auth/routers/`** — HTTP only: parse the body, check the
  role, call a service, serialize the answer. No business rules here.
- **`src/prior_auth/services/`** — the rules. `submissions.py` owns
  validation, `review.py` owns the queue/claim/decide flow,
  `visibility.py` owns who sees what, `support.py` owns the
  support search. A rule change touches one file.
- **`src/prior_auth/models.py`** — the tables, plus the invariants that
  belong to the data itself (audit rows are append-only, the request
  outcome is derived from procedures, never stored twice).
- **`src/prior_auth/clock.py`** — a tiny injectable clock. Every date
  rule reads from it, so tests pin "today" and stop depending on the
  day the suite runs.

### The request lifecycle

```
submitted ──claim──▶ claimed ──decide──▶ decided (final)
    ▲                    │  ▲
    │                    │  │ reassign (admin)
    │                    └──┘
```

Per-procedure status goes `pending → approved | denied`. The request
outcome is derived: all approved → `approved`, all denied → `denied`,
mixed → `partially_approved`, none decided yet → `pending`.

## Decisions and assumptions

The requirements came straight from the business, and a few of them
needed a call. Here's every call I made, and why.

**More than 30 units is "almost always a typo" — so it's a rejection,
with an escape hatch.** A wrong unit count could authorize 100x the
care, so silently accepting it felt wrong — but "almost always" isn't
"always" (some infusions genuinely run past 30 units). The compromise:
over 30 units is rejected with a specific error, unless the office sets
`units_confirmed: true` on that procedure. The office has to say, in
the payload, "yes, I checked this one."

**"Tell them exactly what to fix" means all of it, at once.** A
submission can fail for several independent reasons, and the API returns
every error in one response, each with a `field`, a `code`, a `message`,
and a `fix`. Fixing one thing and resubmitting to discover the next
thing is the complaint the UM team quoted — the API shouldn't do that
to offices. That includes the coverage check, which runs even when the
date of service itself is invalid: coverage against the submitted date
is still useful information, and suppressing it would hide a second
problem until the next round trip.

**Every error uses one envelope.** Auth failures, schema failures and
domain failures all come back as
`{"error": {"code", "message", "errors"?}}` — never a bare `{"detail":
...}` from one layer and a different shape from another. The OpenAPI
spec documents the 401/403/404/409/422 responses on every route, with
the shared `ErrorEnvelope` model, and the token format is written into
the API description so a partner can build from the docs alone.

**A request you may not see returns 404, not 403.** A 403 would
confirm the request exists, so a caller could enumerate request IDs by
watching the status code. The same applies to audit trails, and to
patient availability on submit: one error code
(`PATIENT_NOT_AVAILABLE`) covers both "no such patient" and "not
linked to your practice".

**The conflict rule applies to reading, not just to deciding.** "A
reviewer must never review a patient they treat" means they must never
see the case at all: requests for patients they treat never appear in
their queue, and reading the request or its audit trail returns 404.
The queue view also never carries a clinical note — the note is visible
only after claiming a case (and only if the reviewer doesn't treat that
patient).

**Claim, decide and reassign are atomic.** Each is a single conditional
`UPDATE ... WHERE status = ...`, and the row count decides the outcome.
Two reviewers racing for the same request get one 200 and one 409 —
the loser never silently steals the claim, and two concurrent decisions
can't both land. The conflict is re-checked at decide time too, in
case a treating link was added after the claim.

**Dates are judged in the practice's timezone, not the server's.** The
offices are nationwide, Maine to Hawaii. A date of service that is still
today in Honolulu is already yesterday in Portland, so "is this date in
the past?" is answered in the submitting practice's local timezone
(each practice stores an IANA timezone). "More than a year out" is one
calendar year in that same timezone — the same date next year (Feb 29
clamps to Feb 28), not a fixed 365 days. Dates of service are stored as
plain dates; all timestamps are timezone-aware UTC.

**The patient must have active coverage *on the date of service*, not
today.** A patient whose coverage ends in June can still get a May
procedure approved, and can't get a July one approved. Coverage is a
window (`effective_from` → `effective_to`), and the check is "does a
window contain the date of service?" Overlapping windows — two plans,
a renewal overlap — are routine, so the check asks whether *any*
window covers the date rather than expecting exactly one.

**Procedure codes are validated for shape only.** `72148` passes and
`00000` passes too: there is no CPT/HCPCS/ICD-10 reference table in
this service, so a code that doesn't exist anywhere can still be
authorized. That is a real gap. The production version should validate
against a reference table (or a code-list service) and return
`INVALID_PROCEDURE_CODE` / `INVALID_DIAGNOSIS` for unknown codes.

**The same procedure twice in one submission is rejected.** Two
identical lines would double-authorize the same procedure and force
two separate decisions for the same thing. Combine the units into one
line (`DUPLICATE_PROCEDURE`).

**The member view includes the diagnosis.** The spec's "per-procedure
approval only" is about the decision, not about hiding the member's own
diagnosis from them — the member view carries `diagnosis_icd10` because
it's their own diagnosis on their own request. What it never carries is
the clinical note, denial reasons, or internal actor IDs.

**Seeding never wipes.** The seed inserts rows only when absent and
touches nothing else, so re-running it (or restarting a container)
cannot delete live requests or the audit trail. A destructive reset
exists (`scripts/seed.py --wipe`, plus `PRIOR_AUTH_ALLOW_WIPE=1`) but
is never the default and never runs at container start. The seeded
"already decided" request carries its own submitted/claimed/decided
audit events — a decided request with an empty audit trail would be
exactly the failure this service exists to prevent.

**The audit trail is append-only, and enforced — not just promised.**
SQLAlchemy listeners raise on any update or delete of an audit row, and
`docs/audit_trigger.sql` carries the equivalent Postgres trigger for
anything that reaches the database outside this codebase. Audit events
also carry time-ordered ULID ids, so ordering by `(created_at, id)` is
deterministic even when several events share a timestamp.

**List endpoints paginate.** `limit` (default 50, max 200) and
`offset` on `GET /requests`, `GET /queue`, `GET /support/attempts` and
the audit endpoint. One known limitation: the support `error_code`
filter runs in Python, because the errors live in a JSON column and the
portable SQL differs between SQLite and Postgres — at production scale
that filter belongs in the database (a normalized table, or JSONB
containment).

**Schema failures are recorded for support too.** A submission that
fails Pydantic validation (typo'd field, bad date format, empty
procedures) used to leave no trace — and those are the failures a
partner integration hits most often. They now return the same error
envelope and are written to `submission_attempts` like any other
rejection.

**The Postgres path is documented, not yet exercised.** The suite runs
on SQLite (foreign keys enforced), and the docker-compose Postgres
setup is written but has not been run in this environment (no Docker
available here). Before treating Postgres as verified, run the suite
against it — the seed FK ordering, JSON handling and `ORDER BY` tie
behaviour are exactly the places the two databases differ.

**Offices see the denial reason; members never do.** The spec only
explicitly hides notes and reasoning from members. The denial reason is
the actionable feedback an office needs to fix a request (it's what a
denial letter contains in the real world), so the office view includes
it. The member view is a separate serializer that physically cannot
carry a note, a denial reason, or an internal actor ID — the fields
don't exist on it, so a future change can't leak them by accident.

**Reviewers see the queue and their own claimed work — not other
reviewers' in-progress requests.** The spec says reviewers pick work up
from the queue; it doesn't say they can browse each other's desks. So a
reviewer can list unclaimed submitted requests plus the ones they
claimed. Admins see everything.

**Support uses the admin role.** There are four roles in the spec and
no separate support role, so the support search endpoints are
admin-only. If a dedicated support role is added later (auditors are
already on the roadmap), the search logic doesn't change — only the
role check does. That's why visibility lives in one module.

**Decisions are final, and "final" is enforced, not just documented.**
A second decision attempt gets a 409, and the original decision still
stands. Appeals are a separate process and not part of this project.

**Reassign works on claimed requests — and on unclaimed ones too.**
The spec describes an admin handing a claimed request to someone else.
Letting an admin assign an unclaimed request directly is the same
operation with the same checks (target must be a reviewer, must not
treat the patient), and it's how a team lead actually clears a stuck
queue. Documented here so it isn't a surprise. Reassigning to the
reviewer who already holds the request is a no-op: it returns the
request unchanged and writes no audit event for a non-event.

**Seed dates are relative to today.** Coverage windows and the two
pre-seeded requests are computed from the current date, so the seed
doesn't quietly expire a month after you clone the repo.

**No notifications yet.** The wishlist asks for decision
notifications and reviewer workload. Workload is built
(`GET /admin/reviewers/workload` — open claimed requests per reviewer).
Notifications aren't: they'd need an outbox and a delivery mechanism,
and inventing a half-hearted one would be worse than leaving the gap
visible. It's the obvious next feature.

**No idempotency keys.** Retried submissions create a second request.
That's a real gap for partner integrations (networks retry), and the
honest place to fix it is an `Idempotency-Key` header on `POST
/requests` — noted here, not silently skipped.

**Everything is synthetic.** All names, dates, and codes in the seed
data are invented. No real patient data, no real provider data.

## API reference

Interactive docs at `/docs`. The short version:

| Method | Path | Role | What it does |
|---|---|---|---|
| `GET` | `/health` | — | Liveness check |
| `GET` | `/ready` | — | Readiness: DB reachable and seeded (503 until seeded) |
| `POST` | `/requests` | provider office | Submit a request |
| `GET` | `/requests` | any | List requests visible to you |
| `GET` | `/requests/{id}` | any | Read one request (member view for members) |
| `GET` | `/requests/{id}/audit` | admin / office / assigned reviewer | Full audit trail |
| `GET` | `/queue` | reviewer | Unclaimed submitted requests |
| `POST` | `/requests/{id}/claim` | reviewer | Claim a request |
| `POST` | `/requests/{id}/decision` | reviewer (claimer) | Decide all procedures at once |
| `POST` | `/requests/{id}/reassign` | admin | Hand to another reviewer |
| `GET` | `/admin/reviewers/workload` | admin | Open claimed requests per reviewer |
| `GET` | `/support/attempts` | admin | Search submission attempts |
| `GET` | `/support/attempts/{id}` | admin | One attempt, with payload + errors |

Error format: `{"error": {"code": "...", "message": "..."}}`. Rejected
submissions return `422` with an `errors` array — each entry has
`field`, `code`, `message`, and `fix`.

## How I used AI

This project was built with an AI coding agent (Muse) from the
challenge README, then independently reviewed by a second, separate AI
agent before it was handed over. Concretely:

- **What I asked it to do:** scaffold the project, write the service
  layer and the test suite from the requirements, and write this README.
- **Where it got things wrong:** the first draft of the date validation
  used the server's timezone instead of the practice's (a Honolulu
  office would have had requests rejected a day early); the member view
  initially shared a serializer with the office view, so a denial reason
  could have leaked to members through a future field addition; and the
  seed data used fixed 2026 dates that would have expired within weeks.
  All three were caught during testing and fixed — the member view is
  now a separate model that can't carry those fields, and seed dates are
  relative to today.
- **What I checked myself:** the full test suite (125 tests) and the
  end-to-end demo were run by hand, the API was started live and hit
  with curl, and the reviewer's findings were applied and re-tested
  before this was called done. Anything in here I couldn't verify is
  listed under "Known limits" in the handoff, not papered over.
- **What the independent review caught:** the seed step wiped the
  database on every container start (and would have crashed on Postgres
  once audited work existed); overlapping coverage windows crashed
  submissions with a 500; a treating reviewer could read the full case
  file even though they couldn't claim it; schema-level rejections left
  no support record; auth and schema errors used different envelopes;
  the seeded decided request had an empty audit trail; and claim/decide
  were check-then-act with no locking, so two simultaneous claims could
  both succeed. All fixed, with a regression test per finding in
  `tests/test_review_findings.py`.

## Project layout

```
prior-auth-api/
├── src/prior_auth/
│   ├── main.py            # FastAPI app, exception handlers, routers
│   ├── config.py          # DATABASE_URL (Postgres in compose, SQLite locally)
│   ├── database.py        # engine + session dependency
│   ├── clock.py           # injectable clock (date rules read from this)
│   ├── ids.py             # time-ordered ULIDs (deterministic ordering)
│   ├── auth.py            # fake bearer token: <user_id>:<role>
│   ├── errors.py          # ApiError / ValidationErrors + handlers
│   ├── models.py          # SQLAlchemy models (audit is append-only)
│   ├── schemas.py         # Pydantic in/out shapes (incl. member view)
│   ├── seed_data.py       # synthetic seed data (insert-if-absent)
│   ├── services/          # the rules: submissions, review, visibility, support
│   └── routers/           # HTTP only: requests, queue, admin, support
├── docs/
│   └── audit_trigger.sql  # Postgres trigger: audit rows can't change
├── scripts/
│   ├── seed.py            # seed the database
│   └── demo.py            # one-command end-to-end demo (PASS/FAIL per step)
├── tests/                 # pytest, in-memory SQLite, pinned clock
├── docker-compose.yml     # Postgres + API
├── Dockerfile
└── pyproject.toml
```

## License

MIT. See `LICENSE`.
