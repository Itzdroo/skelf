"""A saved case is the trace the visitor was looking at, not a re-run of it.

Saving a case used to hand the request to the analyzer again, so the account
received a fresh analysis under the same name: with a fixed window the numbers
could move with a wider fetched history, and with to_block=latest the re-run
could read a different window entirely. The visitor decided to keep a screen,
and the store kept something else.

These tests post a payload that deliberately differs from what the analyzer
returns for the same request, and assert that the payload is what is stored.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import auth as auth_module
from app.main import create_app
from app.services.cases import CaseStore

from conftest import ADDR

USERS = {"refresh-alice": "alice@example.com"}


class FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class FakeAnalyzer:
    """A store, and an analysis whose summary says it was a re-run."""

    def __init__(self, store: CaseStore, payload) -> None:
        self.cases = store
        self._payload = payload
        self.settings = SimpleNamespace(public_demo=False)
        self.analyses = 0

    def cached(self, request):
        return None

    def analyze(self, request, budget=None):
        self.analyses += 1
        return self._payload


@pytest.fixture()
def app_and_store(tmp_path, monkeypatch, empty_payload):
    def refresh(url, headers=None, json=None, timeout=None):
        token = (json or {}).get("refresh_token")
        email = USERS.get(token)
        if email is None:
            return FakeResponse(400, {})
        return FakeResponse(
            200,
            {
                "access_token": "access",
                "refresh_token": token,
                "user": {"id": email, "email": email, "app_metadata": {"provider": "github"}},
            },
        )

    monkeypatch.setattr(auth_module.requests, "post", refresh)
    monkeypatch.setenv("PUBLIC_DEMO", "false")
    monkeypatch.setenv("SKELF_ANALYSIS_INPROCESS", "1")
    app = create_app()
    app.state.settings = SimpleNamespace(
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon",
        public_demo=False,
    )
    store = CaseStore(tmp_path / "cases.db")
    analyzer = FakeAnalyzer(store, empty_payload)
    app.state.analyzer = analyzer
    return app, store, analyzer, empty_payload


def _client(app) -> TestClient:
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set("skelf_session", "refresh-alice")
    return client


def _request() -> dict:
    return {"target": ADDR, "from_block": 0, "to_block": 10}


def test_the_stored_case_is_the_payload_the_client_sent(app_and_store) -> None:
    app, _store, analyzer, empty_payload = app_and_store
    seen = empty_payload.model_copy(deep=True)
    seen.report.summary = "The trace the visitor was looking at."

    response = _client(app).post(
        "/api/cases",
        json={"name": "Kept case", "request": _request(), "payload": seen.model_dump(mode="json")},
    )
    assert response.status_code == 201, response.text

    stored = _client(app).get(f"/api/cases/{response.json()['case_id']}").json()
    assert stored["payload"]["report"]["summary"] == "The trace the visitor was looking at."
    # And the analyzer was never asked to produce it: a re-run is what the
    # visitor did not ask for.
    assert analyzer.analyses == 0


def test_without_a_payload_the_case_is_analysed_as_before(app_and_store) -> None:
    app, _store, analyzer, empty_payload = app_and_store

    response = _client(app).post("/api/cases", json={"name": "Re-run case", "request": _request()})
    assert response.status_code == 201, response.text

    stored = _client(app).get(f"/api/cases/{response.json()['case_id']}").json()
    assert stored["payload"]["report"]["summary"] == empty_payload.report.summary
    assert analyzer.analyses == 1


def test_a_payload_for_another_wallet_is_refused(app_and_store) -> None:
    app, _store, _analyzer, empty_payload = app_and_store
    other = empty_payload.model_copy(deep=True)
    other.metadata.target = "0x" + "cd" * 20

    response = _client(app).post(
        "/api/cases",
        json={"name": "Mismatched", "request": _request(), "payload": other.model_dump(mode="json")},
    )
    assert response.status_code == 422, response.text
    assert "different chain or wallet" in response.json()["detail"]["message"]


def test_a_payload_from_another_window_is_refused(app_and_store) -> None:
    app, _store, _analyzer, empty_payload = app_and_store
    other = empty_payload.model_copy(deep=True)
    other.metadata.from_block = 5
    other.metadata.requested_from_block = 5

    response = _client(app).post(
        "/api/cases",
        json={"name": "Mismatched window", "request": _request(), "payload": other.model_dump(mode="json")},
    )
    assert response.status_code == 422, response.text
    assert "different starting block" in response.json()["detail"]["message"]


def test_the_stored_request_keeps_the_window_the_case_ran_on(app_and_store) -> None:
    """A case asked for with to_block "latest" stores the window it actually read.

    "latest" meant "whatever the tip is now" when somebody pressed go. Replaying
    the request as written re-reads the tip - a different window under the same
    case name - or, once the window is wide enough, a range the provider refuses
    outright. The window that produced the trace is the case.
    """

    app, _store, _analyzer, empty_payload = app_and_store
    seen = empty_payload.model_copy(deep=True)
    seen.metadata.from_block = 16_905_890
    seen.metadata.to_block = 16_905_894

    response = _client(app).post(
        "/api/cases",
        json={
            "name": "Aged request",
            "request": {"target": ADDR, "from_block": 16_905_890, "to_block": "latest"},
            "payload": seen.model_dump(mode="json"),
        },
    )
    assert response.status_code == 201, response.text

    stored = _client(app).get(f"/api/cases/{response.json()['case_id']}").json()
    assert stored["request"]["to_block"] == 16_905_894
    assert stored["request"]["from_block"] == 16_905_890
