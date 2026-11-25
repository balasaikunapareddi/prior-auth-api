"""API surface: health, docs, and the shape of the whole thing."""

from conftest import ADMIN


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_openapi_docs_are_served(client):
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    spec = resp.json()
    assert spec["info"]["title"].startswith("Oxbridge Health")
    paths = spec["paths"]
    for expected in (
        "/requests",
        "/requests/{request_id}",
        "/requests/{request_id}/audit",
        "/queue",
        "/requests/{request_id}/claim",
        "/requests/{request_id}/decision",
        "/requests/{request_id}/reassign",
        "/admin/reviewers/workload",
        "/support/attempts",
        "/support/attempts/{attempt_id}",
    ):
        assert expected in paths, f"missing {expected}"


def test_docs_ui_is_served(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200


def test_seeded_queue_is_visible_to_reviewers(client):
    from conftest import REVIEWER_1

    resp = client.get("/queue", headers=REVIEWER_1)
    assert resp.status_code == 200
    assert any(r["id"] == "req-seed-queued" for r in resp.json())


def test_error_envelope_shape(client):
    resp = client.get("/requests/nope", headers=ADMIN)
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert "not found" in body["error"]["message"].lower()
