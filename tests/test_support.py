"""Support search: when an office calls, the desk needs to find the
attempt and see exactly what was sent and why it failed.
"""

from conftest import ADMIN, OFFICE_HARBOR, REVIEWER_1, submit, submit_and_get_id


def test_search_by_outcome_rejected(client):
    submit(client, procedures=[{"code": "72148", "units": 45}])
    resp = client.get("/support/attempts", params={"outcome": "rejected"}, headers=ADMIN)
    assert resp.status_code == 200
    assert len(resp.json()) >= 1
    assert all(a["outcome"] == "rejected" for a in resp.json())


def test_search_by_error_code(client):
    submit(client, patient_id="p-002", date_of_service="2026-12-15")
    resp = client.get(
        "/support/attempts", params={"error_code": "NO_ACTIVE_COVERAGE"}, headers=ADMIN
    )
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    attempt = resp.json()[0]
    assert attempt["patient_id"] == "p-002"
    assert any(e["code"] == "NO_ACTIVE_COVERAGE" for e in attempt["errors"])


def test_search_by_patient(client):
    submit(client, procedures=[{"code": "72148", "units": 45}])
    submit(client, patient_id="p-002", date_of_service="2026-12-15")
    resp = client.get("/support/attempts", params={"patient_id": "p-002"}, headers=ADMIN)
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    assert resp.json()[0]["patient_id"] == "p-002"


def test_search_by_practice(client):
    submit(client, procedures=[{"code": "72148", "units": 45}])
    resp = client.get(
        "/support/attempts", params={"practice_id": "practice-harbor"}, headers=ADMIN
    )
    assert resp.status_code == 200
    assert all(a["practice_id"] == "practice-harbor" for a in resp.json())


def test_attempt_detail_shows_payload_and_errors(client):
    submit(client, procedures=[{"code": "72148", "units": 45}])
    attempts = client.get("/support/attempts", headers=ADMIN).json()
    attempt_id = attempts[0]["id"]
    resp = client.get(f"/support/attempts/{attempt_id}", headers=ADMIN)
    assert resp.status_code == 200
    body = resp.json()
    assert body["payload"]["procedures"][0]["units"] == 45
    assert body["errors"][0]["fix"]  # the actionable fix is stored too


def test_unknown_attempt_is_404(client):
    assert client.get("/support/attempts/nope", headers=ADMIN).status_code == 404


def test_support_endpoints_are_admin_only(client):
    assert client.get("/support/attempts", headers=OFFICE_HARBOR).status_code == 403
    assert client.get("/support/attempts", headers=REVIEWER_1).status_code == 403


def test_search_by_date_window(client):
    submit(client, procedures=[{"code": "72148", "units": 45}])
    # The attempt happened on the pinned clock date, 2026-11-24.
    resp = client.get(
        "/support/attempts",
        params={"from_date": "2026-11-24", "to_date": "2026-11-24"},
        headers=ADMIN,
    )
    assert resp.status_code == 200
    assert len(resp.json()) >= 1
    resp = client.get(
        "/support/attempts",
        params={"from_date": "2026-11-25", "to_date": "2026-11-26"},
        headers=ADMIN,
    )
    assert resp.json() == []


def test_no_results_is_empty_list_not_error(client):
    resp = client.get(
        "/support/attempts", params={"error_code": "NOPE_NOT_A_CODE"}, headers=ADMIN
    )
    assert resp.status_code == 200
    assert resp.json() == []
