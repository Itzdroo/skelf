"""A saved case belongs to the account that saved it.

The store was single-analyst: no owner column, and the four case routes carried
only the demo guard. On a deployment with the demo flag off, any visitor could
list, open and delete every case. These tests are the two-account pass: each
account sees its own case, cannot see, open or delete the other's, and a visitor
with no session is refused.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import auth as auth_module
from app.main import create_app
from app.services.cases import LEGACY_OWNER, CaseStore

from conftest import ADDR

USERS = {"refresh-alice": "alice@example.com", "refresh-bob": "bob@example.com"}


class FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class FakeAnalyzer:
    """Enough of a FlowAnalyzer for the case routes: a store and one analysis."""

    def __init__(self, store: CaseStore, payload) -> None:
        self.cases = store
        self._payload = payload
        self.settings = SimpleNamespace(public_demo=False)

    def cached(self, request):
        return None

    def analyze(self, request, budget=None):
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
    # The route hands the analysis to a child process unless this is set; the
    # fake analyzer below stands in for the trace, so it must be called here.
    monkeypatch.setenv("SKELF_ANALYSIS_INPROCESS", "1")
    app = create_app()
    app.state.settings = SimpleNamespace(
        supabase_url="https://example.supabase.co",
        supabase_anon_key="anon",
        public_demo=False,
    )
    store = CaseStore(tmp_path / "cases.db")
    app.state.analyzer = FakeAnalyzer(store, empty_payload)
    return app, store


def _client(app, token: str | None) -> TestClient:
    client = TestClient(app, base_url="https://testserver")
    if token:
        client.cookies.set("skelf_session", token)
    return client


def _create(client: TestClient, name: str):
    return client.post(
        "/api/cases",
        json={"name": name, "request": {"target": ADDR, "from_block": 0, "to_block": 10}},
    )


def test_each_account_sees_only_its_own_case(app_and_store) -> None:
    app, _store = app_and_store
    alice, bob = _client(app, "refresh-alice"), _client(app, "refresh-bob")

    first = _create(alice, "Alice case")
    assert first.status_code == 201, first.text
    assert _create(bob, "Bob case").status_code == 201

    alice_list = alice.get("/api/cases").json()
    bob_list = bob.get("/api/cases").json()
    assert [case["name"] for case in alice_list] == ["Alice case"]
    assert [case["name"] for case in bob_list] == ["Bob case"]


def test_one_account_cannot_open_or_delete_the_others_case(app_and_store) -> None:
    app, _store = app_and_store
    alice, bob = _client(app, "refresh-alice"), _client(app, "refresh-bob")

    case_id = _create(alice, "Alice case").json()["case_id"]

    # 404, not 403: a stranger learns nothing about whether the case exists.
    assert bob.get(f"/api/cases/{case_id}").status_code == 404
    assert bob.delete(f"/api/cases/{case_id}").status_code == 404

    # And it is still there for its owner.
    assert alice.get(f"/api/cases/{case_id}").status_code == 200
    assert [case["name"] for case in alice.get("/api/cases").json()] == ["Alice case"]


def test_a_visitor_with_no_session_is_refused(app_and_store) -> None:
    app, _store = app_and_store
    anonymous = _client(app, None)

    response = _create(anonymous, "Nobody's case")
    assert response.status_code == 401
    assert "Sign in" in response.json()["detail"]["message"]
    assert anonymous.get("/api/cases").status_code == 401


def test_cases_saved_before_ownership_exist_are_visible_to_nobody(app_and_store) -> None:
    app, store = app_and_store
    alice = _client(app, "refresh-alice")
    first = _create(alice, "Alice case")
    assert first.status_code == 201, first.text

    # Simulate a row written before the column existed: the migration gives it
    # the sentinel, which no session can present.
    with store._connect() as connection:
        connection.execute("update cases set owner_email = ?", (LEGACY_OWNER,))
        connection.commit()

    assert alice.get("/api/cases").json() == []


def test_on_the_demo_a_signed_in_account_keeps_its_case_and_a_visitor_cannot(app_and_store) -> None:
    # The flag means what the copy says: off for a visitor who has not signed in,
    # on for one who has. A signed-out visitor is told the feature is off rather
    # than told to sign in, because signing in is not what turns it on for them.
    app, store = app_and_store
    app.state.settings.public_demo = True
    app.state.analyzer.settings.public_demo = True

    visitor = _client(app, None)
    refused = _create(visitor, "Nobody's case")
    assert refused.status_code == 403
    message = refused.json()["detail"]["message"]
    assert "Sign in to save or open a case" in message
    # The refusal ends with the same sentence the panel prints, so the two cannot
    # describe one fact in two different ways on the same screen.
    assert "a deploy can wipe saved cases" in message

    alice = _client(app, "refresh-alice")
    created = _create(alice, "Alice case")
    assert created.status_code == 201, created.text
    assert [case["name"] for case in alice.get("/api/cases").json()] == ["Alice case"]
    assert alice.get(f"/api/cases/{created.json()['case_id']}").status_code == 200
