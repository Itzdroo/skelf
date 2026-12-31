"""The public app's own limits: traces per client, signups per client, quota.

The analyze endpoint spends provider allowance on every trace and holds the
single instance for about a minute on a cache miss, and nothing stopped one
visitor looping it. The signup box is open by design and wrote a row per
request. Both now have a per-client window, and a provider whose allowance is
spent answers with one plain sentence instead of a provider error or a thinner
trace.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.core.exceptions import QUOTA_SPENT_MESSAGE, provider_quota_exhausted
from app.main import create_app
from app.services import quota_guard


@pytest.fixture(autouse=True)
def clean_windows():
    routes._analyze_hits.clear()
    routes._signup_hits.clear()
    routes._enquiry_hits.clear()
    quota_guard.reset()
    yield
    routes._analyze_hits.clear()
    routes._signup_hits.clear()
    quota_guard.reset()


@pytest.fixture()
def demo_client(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "demo.sqlite3"))
    return TestClient(create_app())


def test_one_client_cannot_loop_the_trace(demo_client):
    """The seventh trace inside the window is refused, and the sixth was not."""

    for _ in range(routes.ANALYZE_MAX_PER_WINDOW):
        assert routes.analyze_rate_limited("203.0.113.7") is False
    assert routes.analyze_rate_limited("203.0.113.7") is True
    # A different visitor is unaffected by someone else's loop.
    assert routes.analyze_rate_limited("203.0.113.8") is False


def test_the_analyze_limit_answers_in_words(demo_client, monkeypatch):
    async def no_trace(*args, **kwargs):  # a trace would never be reached
        raise AssertionError("the trace ran while the client was over its limit")

    monkeypatch.setattr(routes, "_analyze_with_deadline", no_trace)
    for _ in range(routes.ANALYZE_MAX_PER_WINDOW):
        routes.analyze_rate_limited("198.51.100.4")
    response = demo_client.post(
        "/api/analyze",
        json={
            "target": "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea",
            "from_block": 16905890,
            "to_block": 16905894,
            "chain": "ethereum",
        },
        headers={"x-forwarded-for": "198.51.100.4"},
    )
    assert response.status_code == 429
    detail = response.json()["detail"]
    assert "traces in a minute" in detail["message"]
    assert response.headers.get("retry-after") == "60"


def test_a_spent_allowance_is_answered_before_any_read(demo_client, monkeypatch):
    async def no_trace(*args, **kwargs):
        raise AssertionError("a trace ran while the provider's allowance was spent")

    monkeypatch.setattr(routes, "_analyze_with_deadline", no_trace)
    quota_guard.note_spent("Alchemy")
    response = demo_client.post(
        "/api/analyze",
        json={
            "target": "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea",
            "from_block": 16905890,
            "to_block": 16905894,
            "chain": "ethereum",
        },
    )
    assert response.status_code == 429
    assert response.json()["detail"]["message"] == QUOTA_SPENT_MESSAGE
    assert response.headers.get("retry-after") == "900"


def test_only_a_spent_allowance_matches_the_quota_markers():
    assert provider_quota_exhausted("Your app has exceeded its compute units per second capacity")
    assert provider_quota_exhausted("Free API access is limited to 100,000 requests/day")
    assert provider_quota_exhausted("Max rate limit reached")
    # A transient refusal is a retry, not a spent allowance.
    assert not provider_quota_exhausted("Too many requests")
    assert not provider_quota_exhausted("execution reverted")


def test_the_signup_box_is_capped_per_client(demo_client):
    for index in range(routes.SIGNUP_MAX_PER_WINDOW):
        response = demo_client.post(
            "/api/signup",
            json={"email": f"visitor{index}@example.com", "consent": True},
            headers={"x-forwarded-for": "192.0.2.55"},
        )
        assert response.status_code in {200, 201}, response.text
    over = demo_client.post(
        "/api/signup",
        json={"email": "another@example.com", "consent": True},
        headers={"x-forwarded-for": "192.0.2.55"},
    )
    assert over.status_code == 429


def test_an_admin_route_looks_like_a_route_that_is_not_there(demo_client):
    """No key and a wrong key answer the same 404, body included.

    A 403 said the private view exists and that a key would open it, which is
    something a stranger has no business learning from a status code.
    """

    missing = demo_client.get("/api/signups")
    wrong = demo_client.get("/api/signups", headers={"x-admin-key": "not-the-key"})
    absent = demo_client.get("/api/definitely-not-a-route")
    assert missing.status_code == wrong.status_code == 404
    assert missing.json() == wrong.json()
    assert absent.status_code == 404
