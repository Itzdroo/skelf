from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.main import create_app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "cache.sqlite3"))
    monkeypatch.setenv("ANALYTICS_DB_PATH", str(tmp_path / "analytics.sqlite3"))
    monkeypatch.setenv("ADMIN_KEY", "test-admin-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    routes._enquiry_hits.clear()
    return TestClient(create_app())


def admin(client: TestClient) -> dict[str, str]:
    return {"X-Admin-Key": "test-admin-key"}


def test_enquiry_stored_and_exported(client):
    response = client.post(
        "/api/enquiry",
        json={"name": "A Investigator", "email": "Case@Example.com", "message": "Wallet drained on 3 Dec."},
    )
    assert response.status_code == 201
    assert response.json() == {"ok": True}

    listed = client.get("/api/enquiries", headers=admin(client)).json()
    assert listed["count"] == 1
    row = listed["enquiries"][0]
    assert row["name"] == "A Investigator"
    assert row["email"] == "case@example.com"
    assert row["message"] == "Wallet drained on 3 Dec."

    csv_text = client.get("/api/enquiries", params={"format": "csv"}, headers=admin(client)).text
    assert "case@example.com" in csv_text


def test_enquiry_rejects_bad_email_and_empty_fields(client):
    assert client.post("/api/enquiry", json={"name": "A", "email": "not-an-email", "message": "hi"}).status_code == 422
    assert client.post("/api/enquiry", json={"name": "", "email": "a@b.co", "message": "hi"}).status_code == 422
    assert client.post("/api/enquiry", json={"name": "A", "email": "a@b.co", "message": "  "}).status_code == 422
    assert client.get("/api/enquiries", headers=admin(client)).json()["count"] == 0


def test_enquiry_length_caps(client):
    long_message = "x" * (routes.MAX_ENQUIRY_MESSAGE + 1)
    response = client.post("/api/enquiry", json={"name": "A", "email": "a@b.co", "message": long_message})
    assert response.status_code == 422
    long_name = "n" * (routes.MAX_ENQUIRY_NAME + 1)
    assert client.post("/api/enquiry", json={"name": long_name, "email": "a@b.co", "message": "hi"}).status_code == 422
    assert client.get("/api/enquiries", headers=admin(client)).json()["count"] == 0


def test_enquiry_honeypot_dropped(client):
    response = client.post(
        "/api/enquiry",
        json={"name": "Bot", "email": "bot@example.com", "message": "buy pills", "company": "Spam Inc"},
    )
    assert response.status_code == 201
    assert client.get("/api/enquiries", headers=admin(client)).json()["count"] == 0


def test_enquiry_rate_limited(client):
    payload = {"name": "A", "email": "a@b.co", "message": "hello"}
    for _ in range(routes.ENQUIRY_MAX_PER_WINDOW):
        assert client.post("/api/enquiry", json=payload).status_code == 201
    assert client.post("/api/enquiry", json=payload).status_code == 429


def test_enquiry_export_needs_admin_key(client):
    client.post("/api/enquiry", json={"name": "A", "email": "a@b.co", "message": "hello"})
    assert client.get("/api/enquiries").status_code == 404


def test_summary_counts_enquiries(client):
    client.post("/api/enquiry", json={"name": "A", "email": "a@b.co", "message": "hello"})
    summary = client.get("/api/analytics/summary", headers=admin(client)).json()
    assert summary["enquiries"] == 1
