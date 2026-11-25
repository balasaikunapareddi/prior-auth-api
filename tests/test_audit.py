"""Audit trail: every step recorded, with who and when — and no way to
rewrite it. (This is the test that would have caught last year's audit
finding: a request marked "approved" with no record of who approved it.)
"""

from conftest import ADMIN, OFFICE_HARBOR, REVIEWER_1, REVIEWER_3, submit_and_get_id


def _full_flow(client):
    request_id = submit_and_get_id(
        client,
        procedures=[{"code": "72148", "units": 1}, {"code": "70553", "units": 1}],
    )
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    procs = client.get(f"/requests/{request_id}", headers=ADMIN).json()["procedures"]
    client.post(
        f"/requests/{request_id}/decision",
        json={
            "decisions": [
                {"procedure_id": procs[0]["id"], "decision": "approved"},
                {
                    "procedure_id": procs[1]["id"],
                    "decision": "denied",
                    "denial_reason": "Duplicate imaging.",
                },
            ]
        },
        headers=REVIEWER_1,
    )
    return request_id


def test_audit_records_submit_claim_decide_in_order(client):
    request_id = _full_flow(client)
    resp = client.get(f"/requests/{request_id}/audit", headers=ADMIN)
    assert resp.status_code == 200
    actions = [e["action"] for e in resp.json()]
    assert actions == ["submitted", "claimed", "decided"]


def test_audit_events_carry_actor_and_timestamp(client):
    request_id = _full_flow(client)
    events = client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    by_action = {e["action"]: e for e in events}
    assert by_action["submitted"]["actor_user_id"] == "office-harbor"
    assert by_action["claimed"]["actor_user_id"] == "reviewer-1"
    assert by_action["decided"]["actor_user_id"] == "reviewer-1"
    assert all(e["created_at"] for e in events)


def test_decision_audit_event_records_every_procedure_decision(client):
    request_id = _full_flow(client)
    events = client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    decided = [e for e in events if e["action"] == "decided"][0]
    decisions = decided["details"]["decisions"]
    assert len(decisions) == 2
    by_code = {d["code"]: d for d in decisions}
    assert by_code["72148"]["decision"] == "approved"
    assert by_code["70553"]["decision"] == "denied"
    assert by_code["70553"]["denial_reason"] == "Duplicate imaging."


def test_reassign_is_audited(client):
    request_id = submit_and_get_id(client)
    client.post(f"/requests/{request_id}/claim", headers=REVIEWER_1)
    client.post(
        f"/requests/{request_id}/reassign",
        json={"reviewer_id": "reviewer-3"},
        headers=ADMIN,
    )
    events = client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    reassigned = [e for e in events if e["action"] == "reassigned"][0]
    assert reassigned["actor_user_id"] == "admin-1"
    assert reassigned["details"]["from_reviewer"] == "reviewer-1"
    assert reassigned["details"]["to_reviewer"] == "reviewer-3"


def test_decided_request_always_has_a_decider(client):
    # The audit finding that must never recur: "approved" with nobody
    # recorded as the approver.
    request_id = _full_flow(client)
    body = client.get(f"/requests/{request_id}", headers=ADMIN).json()
    assert body["status"] == "decided"
    assert body["decided_by_user_id"] == "reviewer-1"
    assert body["decided_at"] is not None


def test_audit_trail_has_no_mutation_endpoints(client):
    request_id = _full_flow(client)
    events = client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    event_id = events[0]["id"]
    # There is no PUT/DELETE/PATCH route for audit events anywhere.
    assert client.put(f"/requests/{request_id}/audit/{event_id}", json={}, headers=ADMIN).status_code in (404, 405)
    assert client.delete(f"/requests/{request_id}/audit/{event_id}", headers=ADMIN).status_code in (404, 405)
    assert client.patch(f"/requests/{request_id}/audit/{event_id}", json={}, headers=ADMIN).status_code in (404, 405)
    # And the trail is unchanged afterwards.
    again = client.get(f"/requests/{request_id}/audit", headers=ADMIN).json()
    assert [e["action"] for e in again] == ["submitted", "claimed", "decided"]


def test_audit_visible_to_submitting_office_and_assigned_reviewer(client):
    request_id = _full_flow(client)
    assert client.get(f"/requests/{request_id}/audit", headers=OFFICE_HARBOR).status_code == 200
    assert client.get(f"/requests/{request_id}/audit", headers=REVIEWER_1).status_code == 200
    # Another reviewer, not involved, cannot see it (404, not 403).
    assert client.get(f"/requests/{request_id}/audit", headers=REVIEWER_3).status_code == 404
