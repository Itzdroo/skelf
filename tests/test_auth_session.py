"""Sign-in keeps its session in one HttpOnly cookie.

The privacy page promises the only cookie we set is the one keeping you signed
in, so the tests pin both halves: the cookie is HttpOnly and carries the refresh
token rather than the access token, and a request with no cookie is nobody.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import auth as auth_module
from app.main import create_app


class FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def _app():
    app = create_app()
    app.state.settings = SimpleNamespace(supabase_url="https://example.supabase.co", supabase_anon_key="anon")
    return app


def test_a_valid_refresh_token_becomes_one_httponly_cookie(monkeypatch) -> None:
    def refresh(url, headers=None, json=None, timeout=None):
        # The first call exchanges what the browser handed us; the second exchanges
        # the rotated token the cookie now holds.
        assert json["refresh_token"] in {"refresh-abc", "refresh-rotated"}
        return FakeResponse(200, {
            "access_token": "access-1",
            "refresh_token": "refresh-rotated",
            "user": {"id": "u1", "email": "dhruv@example.com", "app_metadata": {"provider": "github"}},
        })

    monkeypatch.setattr(auth_module.requests, "post", refresh)
    app = _app()
    # https, because the session cookie is Secure: a browser will not send it back
    # over http, and a test that pretends otherwise is testing the wrong thing.
    with TestClient(app, base_url="https://testserver") as http:
        response = http.post("/api/auth/session", json={"refresh_token": "refresh-abc"})
        assert response.status_code == 200
        assert response.json()["email"] == "dhruv@example.com"
        cookie = response.headers["set-cookie"]
        assert "skelf_session=refresh-rotated" in cookie
        assert "HttpOnly" in cookie
        assert "access-1" not in cookie

        me = http.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "dhruv@example.com"


def test_a_refused_refresh_token_signs_nobody_in(monkeypatch) -> None:
    monkeypatch.setattr(auth_module.requests, "post", lambda *a, **k: FakeResponse(400, {}))
    app = _app()
    with TestClient(app) as http:
        response = http.post("/api/auth/session", json={"refresh_token": "refresh-bad"})
        assert response.status_code == 401
        assert "set-cookie" not in response.headers


def test_no_cookie_is_nobody(monkeypatch) -> None:
    app = _app()
    with TestClient(app) as http:
        assert http.get("/api/auth/me").status_code == 401
        assert http.post("/api/auth/signout").json() == {"signed_in": False}


def test_the_page_is_told_only_about_providers_that_are_switched_on(monkeypatch) -> None:
    """A button for a provider that is off is a dead end.

    Supabase knows which providers are enabled and the page does not, so the config
    endpoint asks it. GitHub off and Google on must produce exactly one provider:
    the one that will work.
    """

    def settings(url, headers=None, timeout=None):
        return FakeResponse(200, {"external": {"github": False, "google": True, "email": True}})

    monkeypatch.setattr(auth_module.requests, "get", settings)
    auth_module._settings_cache.update({"at": None, "providers": []})
    app = _app()
    with TestClient(app, base_url="https://testserver") as http:
        body = http.get("/api/auth/config").json()
    assert body["providers"] == ["google"]
    assert body["supabase_anon_key"] == "anon"


def test_a_config_read_that_fails_offers_no_button_rather_than_a_broken_one(monkeypatch) -> None:
    def unreachable(url, headers=None, timeout=None):
        raise auth_module.requests.RequestException("no route")

    monkeypatch.setattr(auth_module.requests, "get", unreachable)
    auth_module._settings_cache.update({"at": None, "providers": []})
    app = _app()
    with TestClient(app, base_url="https://testserver") as http:
        response = http.get("/api/auth/config")
    assert response.status_code == 200
    assert response.json()["providers"] == []


def test_the_login_page_has_no_provider_button_of_its_own(monkeypatch) -> None:
    """The buttons come from the config, so the page cannot advertise a dead one."""

    monkeypatch.setattr(auth_module.requests, "get", lambda *a, **k: FakeResponse(200, {"external": {}}))
    auth_module._settings_cache.update({"at": None, "providers": []})
    app = _app()
    with TestClient(app, base_url="https://testserver") as http:
        page = http.get("/login")
    assert page.status_code == 200
    assert 'id="login-providers"' in page.text
    assert "github-signin" not in page.text
    assert "Continue with GitHub" not in page.text


def test_the_exchange_waits_for_the_config_it_needs(monkeypatch) -> None:
    """A race that read as a failed sign-in: the page exchanged the code before
    the config fetch had filled in the Supabase URL, so the token request went to
    our own origin and 404ed. The exchange must hold a config before it runs, and
    the page must not start it from outside that order."""

    script = (Path(__file__).resolve().parents[1] / "app" / "static" / "login.js").read_text()
    exchange = script.split("async function finishPkce", 1)[1].split("async function startProvider", 1)[0]
    assert "await loadConfig()" in exchange
    assert exchange.index("await loadConfig()") < exchange.index("grant_type=pkce")
    assert "boot()" in script


def test_every_page_offers_the_sign_in_and_shows_who_is_signed_in(monkeypatch) -> None:
    """A login nobody can find is a login nobody uses. Every page carries the
    link, and one script fills in the signed-in account for it."""

    monkeypatch.setattr(auth_module.requests, "get", lambda *a, **k: FakeResponse(200, {"external": {}}))
    auth_module._settings_cache.update({"at": None, "providers": []})
    app = _app()
    with TestClient(app, base_url="https://testserver") as http:
        for page in ("/", "/methods", "/check", "/login"):
            body = http.get(page).text
            assert 'id="account-link"' in body, page
            assert "/static/account.js" in body, page


def test_a_trace_with_no_session_offers_to_keep_the_case() -> None:
    """The offer is what makes the header link worth clicking, and it must never
    read as a gate: the trace has already run and is all there."""

    root = Path(__file__).resolve().parents[1]
    page = (root / "app" / "static" / "index.html").read_text()
    assert 'id="save-case-offer"' in page
    assert "stays on your account until you delete it" in page

    script = (root / "app" / "static" / "app.js").read_text()
    assert "offerToSaveCase();" in script
    # after the result is rendered, and hidden again when a run fails
    assert script.index("renderPayload(data);") < script.index("offerToSaveCase();")
    assert "hideSaveCaseOffer();" in script
