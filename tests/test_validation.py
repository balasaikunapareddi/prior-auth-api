"""Submission validation: every rule from the UM requirements, plus the
actionable-error contract (offices must be told exactly what to fix).
"""

from conftest import OFFICE_ALOHA, OFFICE_HARBOR, OFFICE_PRAIRIE, submit, submit_and_get_id


def error_codes(resp) -> set:
    return {e["code"] for e in resp.json()["error"]["errors"]}


def test_happy_path_returns_201_with_procedures(client):
    resp = submit(client)
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "submitted"
    assert body["outcome"] == "pending"
    assert body["procedures"][0]["code"] == "72148"
    assert body["procedures"][0]["status"] == "pending"


def test_past_date_rejected_with_actionable_fix(client):
    resp = submit(client, date_of_service="2026-11-23")
    assert resp.status_code == 422
    assert "DATE_IN_PAST" in error_codes(resp)
    err = resp.json()["error"]["errors"][0]
    assert "retro review" in err["fix"]
    assert err["field"] == "date_of_service"


def test_today_is_accepted(client):
    # "Today" in the practice's timezone (Harbor = Eastern, 10:00 local).
    resp = submit(client, date_of_service="2026-11-24")
    assert resp.status_code == 201, resp.text


def test_date_more_than_a_year_out_rejected(client):
    resp = submit(client, date_of_service="2027-11-25")
    assert resp.status_code == 422
    assert "DATE_TOO_FAR_OUT" in error_codes(resp)


def test_exactly_one_year_out_accepted(client):
    # Casey Nguyen (p-003) has coverage through 2027-12-31, so a date
    # exactly a year out is both in range and covered.
    resp = submit(
        client, OFFICE_PRAIRIE, patient_id="p-003", date_of_service="2027-11-24"
    )
    assert resp.status_code == 201, resp.text


def test_honolulu_practice_uses_honolulu_today(client):
    # Fixed clock is 15:00 UTC = 05:00 in Honolulu, still Nov 24 there.
    # A Nov 24 date of service is "today" in Honolulu too.
    resp = submit(
        client,
        OFFICE_ALOHA,
        patient_id="p-005",
        date_of_service="2026-11-24",
    )
    assert resp.status_code == 201, resp.text


def test_no_active_coverage_on_date_of_service(client):
    # Morgan Reyes' coverage ended 2026-06-30.
    resp = submit(client, patient_id="p-002", date_of_service="2026-12-15")
    assert resp.status_code == 422
    assert "NO_ACTIVE_COVERAGE" in error_codes(resp)


def test_lapsed_coverage_patient_rejected(client):
    # Riley Thompson's coverage ended last year.
    resp = submit(
        client, OFFICE_PRAIRIE, patient_id="p-004", date_of_service="2026-12-15"
    )
    assert resp.status_code == 422
    assert "NO_ACTIVE_COVERAGE" in error_codes(resp)


def test_coverage_boundary_dates_accepted(client):
    # p-001 coverage runs 2026-01-01 to 2026-12-31; last day is covered.
    resp = submit(client, date_of_service="2026-12-31")
    assert resp.status_code == 201, resp.text


def test_patient_not_linked_to_practice_rejected(client):
    # Casey Nguyen belongs to Prairie, not Harbor. The error code is the
    # same as for an unknown patient, deliberately — the API must not
    # reveal which of the two is true.
    resp = submit(client, patient_id="p-003", date_of_service="2026-12-15")
    assert resp.status_code == 422
    assert "PATIENT_NOT_AVAILABLE" in error_codes(resp)
    assert "PATIENT_NOT_LINKED" not in error_codes(resp)


def test_unknown_patient_rejected(client):
    resp = submit(client, patient_id="p-999", date_of_service="2026-12-15")
    assert resp.status_code == 422
    assert "PATIENT_NOT_AVAILABLE" in error_codes(resp)
    assert "PATIENT_NOT_FOUND" not in error_codes(resp)


def test_patient_linked_to_two_practices_can_be_submitted_by_either(client):
    # Jordan is linked to Harbor and Prairie.
    assert submit(client, date_of_service="2026-12-15").status_code == 201
    assert submit(client, OFFICE_PRAIRIE, date_of_service="2026-12-15").status_code == 201


def test_invalid_cpt_code_rejected(client):
    resp = submit(client, procedures=[{"code": "ABC", "units": 1}])
    assert resp.status_code == 422
    assert "INVALID_PROCEDURE_CODE" in error_codes(resp)


def test_hcpcs_code_accepted(client):
    resp = submit(client, procedures=[{"code": "J1100", "units": 1}])
    assert resp.status_code == 201, resp.text


def test_lowercase_hcpcs_normalized(client):
    resp = submit(client, procedures=[{"code": "j1100", "units": 1}])
    assert resp.status_code == 201
    assert resp.json()["procedures"][0]["code"] == "J1100"


def test_zero_units_rejected(client):
    resp = submit(client, procedures=[{"code": "72148", "units": 0}])
    assert resp.status_code == 422
    assert "INVALID_UNITS" in error_codes(resp)


def test_over_30_units_rejected_without_confirmation(client):
    resp = submit(client, procedures=[{"code": "72148", "units": 45}])
    assert resp.status_code == 422
    assert "UNITS_TOO_HIGH" in error_codes(resp)
    err = [e for e in resp.json()["error"]["errors"] if e["code"] == "UNITS_TOO_HIGH"][0]
    assert "units_confirmed" in err["fix"]


def test_exactly_30_units_accepted(client):
    resp = submit(client, procedures=[{"code": "72148", "units": 30}])
    assert resp.status_code == 201, resp.text


def test_over_30_units_accepted_when_confirmed(client):
    resp = submit(
        client, procedures=[{"code": "72148", "units": 45, "units_confirmed": True}]
    )
    assert resp.status_code == 201, resp.text


def test_invalid_icd10_rejected(client):
    resp = submit(client, diagnosis_icd10="not-a-code")
    assert resp.status_code == 422
    assert "INVALID_DIAGNOSIS" in error_codes(resp)


def test_icd10_with_decimal_accepted(client):
    resp = submit(client, diagnosis_icd10="M54.5")
    assert resp.status_code == 201, resp.text
    assert resp.json()["diagnosis_icd10"] == "M54.5"


def test_multiple_errors_returned_at_once(client):
    # Bad code AND a past date AND too many units: the office should see
    # all three in one round trip, not one at a time.
    resp = submit(
        client,
        procedures=[{"code": "XYZ", "units": 99}],
        date_of_service="2026-01-01",
    )
    assert resp.status_code == 422
    assert {"INVALID_PROCEDURE_CODE", "UNITS_TOO_HIGH", "DATE_IN_PAST"} <= error_codes(resp)


def test_empty_procedures_rejected_by_schema(client):
    resp = submit(client, procedures=[])
    assert resp.status_code == 422


def test_only_offices_can_submit(client):
    from conftest import ADMIN, MEMBER_JORDAN, REVIEWER_1

    for headers in (ADMIN, MEMBER_JORDAN, REVIEWER_1):
        resp = submit(client, headers)
        assert resp.status_code == 403, (headers, resp.text)


def test_missing_token_is_401(client):
    resp = client.post("/requests", json={})
    assert resp.status_code == 401


def test_token_role_mismatch_is_401(client):
    # office-harbor's stored role is provider_office; claiming to be an admin fails.
    resp = client.post(
        "/requests",
        json={},
        headers={"Authorization": "Bearer office-harbor:admin"},
    )
    assert resp.status_code == 401


def test_unknown_user_in_token_is_401(client):
    resp = client.post(
        "/requests",
        json={},
        headers={"Authorization": "Bearer nobody:provider_office"},
    )
    assert resp.status_code == 401


def test_unknown_field_rejected(client):
    payload = {
        "patient_id": "p-001",
        "procedures": [{"code": "72148", "units": 1}],
        "diagnosis_icd10": "M54.5",
        "date_of_service": "2026-12-15",
        "surprise_field": "boom",
    }
    resp = client.post("/requests", json=payload, headers=OFFICE_HARBOR)
    assert resp.status_code == 422


def test_rejected_submission_is_recorded_for_support(client):
    from conftest import ADMIN

    submit(client, procedures=[{"code": "72148", "units": 45}])
    resp = client.get(
        "/support/attempts",
        params={"outcome": "rejected", "error_code": "UNITS_TOO_HIGH"},
        headers=ADMIN,
    )
    assert resp.status_code == 200
    assert len(resp.json()) >= 1
    attempt = resp.json()[0]
    assert attempt["patient_id"] == "p-001"
    assert attempt["practice_id"] == "practice-harbor"


def test_accepted_submission_is_recorded_too(client):
    from conftest import ADMIN

    request_id = submit_and_get_id(client)
    resp = client.get(
        "/support/attempts", params={"outcome": "accepted"}, headers=ADMIN
    )
    assert resp.status_code == 200
    assert any(a["request_id"] == request_id for a in resp.json())
