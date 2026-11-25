"""Role-based visibility: who sees what, and what fields they see."""

from conftest import (
    ADMIN,
    MEMBER_CASEY,
    MEMBER_JORDAN,
    OFFICE_ALOHA,
    OFFICE_HARBOR,
    OFFICE_PRAIRIE,
    REVIEWER_1,
    REVIEWER_2,
    submit_and_get_id,
)


def test_member_sees_own_requests_only(client):
    # Jordan has the seeded decided request (req-seed-decided).
    resp = client.get("/requests", headers=MEMBER_JORDAN)
    assert resp.status_code == 200
    ids = {r["id"] for r in resp.json()}
    assert "req-seed-decided" in ids
    assert "req-seed-queued" not in ids  # Avery's request, not Jordan's


def test_member_view_has_no_note_no_reason_no_actor_ids(client):
    resp = client.get("/requests/req-seed-decided", headers=MEMBER_JORDAN)
    assert resp.status_code == 200
    body = resp.json()
    assert "clinical_note" not in body
    assert "submitted_by_user_id" not in body
    assert "decided_by_user_id" not in body
    assert "claimed_by_user_id" not in body
    assert all("denial_reason" not in p for p in body["procedures"])
    # But the outcome is visible, per procedure.
    statuses = {p["code"]: p["status"] for p in body["procedures"]}
    assert statuses == {"95810": "approved", "95811": "denied"}


def test_member_cannot_see_another_members_request(client):
    # 404, not 403: the response must not confirm the request exists.
    resp = client.get("/requests/req-seed-decided", headers=MEMBER_CASEY)
    assert resp.status_code == 404


def test_member_cannot_see_audit_trail(client):
    resp = client.get("/requests/req-seed-decided/audit", headers=MEMBER_JORDAN)
    assert resp.status_code == 404


def test_office_sees_only_its_own_submissions(client):
    resp = client.get("/requests", headers=OFFICE_HARBOR)
    assert resp.status_code == 200
    assert all(r["practice_id"] == "practice-harbor" for r in resp.json())
    assert any(r["id"] == "req-seed-decided" for r in resp.json())


def test_office_cannot_see_another_practices_request(client):
    # 404, not 403: the response must not confirm the request exists.
    resp = client.get("/requests/req-seed-queued", headers=OFFICE_HARBOR)
    assert resp.status_code == 404


def test_office_sees_denial_reason(client):
    # The office needs the reason to know what to fix.
    resp = client.get("/requests/req-seed-decided", headers=OFFICE_HARBOR)
    assert resp.status_code == 200
    denied = [p for p in resp.json()["procedures"] if p["status"] == "denied"][0]
    assert denied["denial_reason"] == "Not medically necessary: home sleep test was negative."


def test_office_sees_clinical_note_they_wrote(client):
    resp = client.get("/requests/req-seed-decided", headers=OFFICE_HARBOR)
    assert resp.json()["clinical_note"] == "Sleep study requested after home test inconclusive."


def test_admin_sees_everything(client):
    resp = client.get("/requests", headers=ADMIN)
    assert resp.status_code == 200
    ids = {r["id"] for r in resp.json()}
    assert {"req-seed-queued", "req-seed-decided"} <= ids


def test_reviewer_sees_queue_and_own_claims_only(client):
    # Reviewer 1 claimed nothing yet in this fixture, but the queue is visible.
    resp = client.get("/queue", headers=REVIEWER_1)
    assert resp.status_code == 200
    assert any(r["id"] == "req-seed-queued" for r in resp.json())
    assert all(r["status"] == "submitted" for r in resp.json())

    # A reviewer cannot read a request claimed by someone else.
    request_id = submit_and_get_id(client, OFFICE_ALOHA, patient_id="p-005")
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    resp = client.get(f"/requests/{request_id}", headers=REVIEWER_2)
    assert resp.status_code == 404


def test_reviewer_can_read_request_they_claimed(client):
    request_id = submit_and_get_id(client, OFFICE_ALOHA, patient_id="p-005")
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    resp = client.get(f"/requests/{request_id}", headers=REVIEWER_1)
    assert resp.status_code == 200


def test_unknown_request_is_404_not_403(client):
    # Don't leak existence: an ID that doesn't exist is a 404 for everyone.
    assert client.get("/requests/nope", headers=ADMIN).status_code == 404
    assert client.get("/requests/nope", headers=MEMBER_JORDAN).status_code == 404


def test_list_status_filter(client):
    resp = client.get("/requests", params={"status": "submitted"}, headers=ADMIN)
    assert resp.status_code == 200
    assert all(r["status"] == "submitted" for r in resp.json())
    assert any(r["id"] == "req-seed-queued" for r in resp.json())
