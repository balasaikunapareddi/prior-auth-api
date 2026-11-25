"""The review workflow: queue, claim, reassign, conflict, decide, finality."""

from conftest import (
    ADMIN,
    OFFICE_ALOHA,
    OFFICE_HARBOR,
    OFFICE_PRAIRIE,
    REVIEWER_1,
    REVIEWER_2,
    REVIEWER_3,
    submit,
    submit_and_get_id,
)


def _two_procedure_request(client):
    return submit_and_get_id(
        client,
        procedures=[{"code": "72148", "units": 1}, {"code": "70553", "units": 1}],
    )


def _decide(client, request_id, headers, decisions):
    return client.post(
        f"/requests/{request_id}/decision", json={"decisions": decisions}, headers=headers
    )


def test_claim_moves_request_out_of_queue(client):
    request_id = submit_and_get_id(client)
    resp = client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    assert resp.status_code == 200
    assert resp.json()["status"] == "claimed"
    assert resp.json()["claimed_by_user_id"] == "reviewer-1"

    queue = client.get("/queue", headers=REVIEWER_1).json()
    assert all(r["id"] != request_id for r in queue)


def test_claim_already_claimed_is_conflict(client):
    request_id = submit_and_get_id(client)
    assert client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1).status_code == 200
    resp = client.post(f"/requests/{request_id}/claim", headers=REVIEWER_3)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "ALREADY_CLAIMED"


def test_reviewer_who_treats_patient_cannot_claim(client):
    # Reviewer 2 (Dr. Alex Chen) treats Casey Nguyen (p-003).
    request_id = submit_and_get_id(
        client, OFFICE_PRAIRIE, patient_id="p-003", date_of_service="2026-12-15"
    )
    resp = client.post(f"/requests/{request_id}/claim", headers=REVIEWER_2)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "REVIEWER_TREATS_PATIENT"


def test_other_reviewer_can_claim_same_request(client):
    request_id = submit_and_get_id(
        client, OFFICE_PRAIRIE, patient_id="p-003", date_of_service="2026-12-15"
    )
    resp = client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    assert resp.status_code == 200


def test_admin_reassigns_to_another_reviewer(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    resp = client.post(
        f"/requests/{request_id}/reassign",
        json={"reviewer_id": "reviewer-3"},
        headers=ADMIN,
    )
    assert resp.status_code == 200
    assert resp.json()["claimed_by_user_id"] == "reviewer-3"
    assert resp.json()["status"] == "claimed"


def test_admin_can_assign_unclaimed_request_directly(client):
    request_id = submit_and_get_id(client)
    resp = client.post(
        f"/requests/{request_id}/reassign",
        json={"reviewer_id": "reviewer-3"},
        headers=ADMIN,
    )
    assert resp.status_code == 200
    assert resp.json()["claimed_by_user_id"] == "reviewer-3"


def test_reassign_to_conflicted_reviewer_forbidden(client):
    request_id = submit_and_get_id(
        client, OFFICE_PRAIRIE, patient_id="p-003", date_of_service="2026-12-15"
    )
    resp = client.post(
        f"/requests/{request_id}/reassign",
        json={"reviewer_id": "reviewer-2"},
        headers=ADMIN,
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "REVIEWER_TREATS_PATIENT"


def test_reassign_to_non_reviewer_rejected(client):
    request_id = submit_and_get_id(client)
    resp = client.post(
        f"/requests/{request_id}/reassign",
        json={"reviewer_id": "office-harbor"},
        headers=ADMIN,
    )
    assert resp.status_code == 422


def test_only_admin_can_reassign(client):
    request_id = submit_and_get_id(client)
    resp = client.post(
        f"/requests/{request_id}/reassign",
        json={"reviewer_id": "reviewer-3"},
        headers=REVIEWER_1,
    )
    assert resp.status_code == 403


def test_decide_approve_all(client):
    request_id = _two_procedure_request(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    procs = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": p["id"], "decision": "approved"} for p in procs],
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "decided"
    assert body["outcome"] == "approved"
    assert body["decided_by_user_id"] == "reviewer-1"
    assert body["decided_at"] is not None
    assert all(p["status"] == "approved" for p in body["procedures"])


def test_decide_mixed_outcome_is_partially_approved(client):
    request_id = _two_procedure_request(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    procs = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [
            {"procedure_id": procs[0]["id"], "decision": "approved"},
            {
                "procedure_id": procs[1]["id"],
                "decision": "denied",
                "denial_reason": "Not medically necessary.",
            },
        ],
    )
    assert resp.status_code == 200
    assert resp.json()["outcome"] == "partially_approved"


def test_decide_all_denied(client):
    request_id = _two_procedure_request(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    procs = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [
            {"procedure_id": p["id"], "decision": "denied", "denial_reason": "No."}
            for p in procs
        ],
    )
    assert resp.json()["outcome"] == "denied"


def test_denial_without_reason_rejected(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    resp = _decide(
        client, request_id, REVIEWER_1, [{"procedure_id": proc["id"], "decision": "denied"}]
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "DENIAL_REASON_REQUIRED"


def test_blank_denial_reason_rejected(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "denied", "denial_reason": "   "}],
    )
    assert resp.status_code == 422


def test_reason_on_approval_rejected(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [
            {
                "procedure_id": proc["id"],
                "decision": "approved",
                "denial_reason": "because",
            }
        ],
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "REASON_ON_APPROVAL"


def test_decision_must_cover_every_procedure(client):
    request_id = _two_procedure_request(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    procs = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": procs[0]["id"], "decision": "approved"}],
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "MISSING_DECISIONS"


def test_decision_for_unknown_procedure_rejected(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": "nope", "decision": "approved"}],
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "UNKNOWN_PROCEDURE"


def test_duplicate_decision_for_same_procedure_rejected(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [
            {"procedure_id": proc["id"], "decision": "approved"},
            {"procedure_id": proc["id"], "decision": "approved"},
        ],
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "DUPLICATE_DECISION"


def test_only_claiming_reviewer_can_decide(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    resp = _decide(
        client,
        request_id,
        REVIEWER_3,
        [{"procedure_id": proc["id"], "decision": "approved"}],
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "NOT_THE_CLAIMING_REVIEWER"


def test_cannot_decide_unclaimed_request(client):
    request_id = submit_and_get_id(client)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    resp = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "approved"}],
    )
    assert resp.status_code == 403


def test_decisions_are_final(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    first = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "approved"}],
    )
    assert first.status_code == 200
    second = _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "denied", "denial_reason": "Changed my mind."}],
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "ALREADY_DECIDED"
    # The original decision still stands.
    body = client.get(f"/requests/{request_id}", headers=ADMIN).json()
    assert body["procedures"][0]["status"] == "approved"


def test_decided_request_cannot_be_claimed_or_reassigned(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "approved"}],
    )
    assert client.post(f"/requests/{request_id}/claim", headers=REVIEWER_3).status_code == 409
    assert (
        client.post(
            f"/requests/{request_id}/reassign",
            json={"reviewer_id": "reviewer-3"},
            headers=ADMIN,
        ).status_code
        == 409
    )


def test_workload_counts_open_claimed_requests(client):
    r1 = submit_and_get_id(client)
    r2 = submit_and_get_id(client, OFFICE_ALOHA, patient_id="p-005")
    client.post(f"/requests/{r1}/claim", headers=REVIEWER_1)
    client.post(f"/requests/{r2}/claim", headers=REVIEWER_1)
    resp = client.get("/admin/reviewers/workload", headers=ADMIN)
    assert resp.status_code == 200
    by_id = {w["reviewer_id"]: w["open_claimed_requests"] for w in resp.json()}
    assert by_id["reviewer-1"] == 2
    assert by_id["reviewer-2"] == 0
    assert by_id["reviewer-3"] == 0


def test_workload_drops_after_decision(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    proc = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"][0]
    _decide(
        client,
        request_id,
        REVIEWER_1,
        [{"procedure_id": proc["id"], "decision": "approved"}],
    )
    resp = client.get("/admin/reviewers/workload", headers=ADMIN)
    by_id = {w["reviewer_id"]: w["open_claimed_requests"] for w in resp.json()}
    assert by_id["reviewer-1"] == 0


def test_workload_is_admin_only(client):
    assert client.get("/admin/reviewers/workload", headers=REVIEWER_1).status_code == 403
