from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def demo_client(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "demo.sqlite3"))
    return TestClient(create_app())


@pytest.fixture()
def normal_client(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_DEMO", "false")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "normal.sqlite3"))
    return TestClient(create_app())


def test_demo_status_reports_mode(demo_client, normal_client):
    # The endpoint now also carries the sentence about what saving means on this
    # instance, so the panel and the API's refusal cannot describe one fact in
    # two different ways on the same screen.
    demo = demo_client.get("/api/demo-status").json()
    real = normal_client.get("/api/demo-status").json()
    assert demo["public_demo"] is True
    assert real["public_demo"] is False
    # One promise on both deployments. The demo used to add that a deploy could
    # wipe saved cases; the store is Postgres and a saved case has outlived ten
    # builds, so the sentence was false, and it sat beside the button that keeps
    # the case. Retention policy is a separate product decision.
    assert "until you delete it" in demo["save_promise"]
    assert "until you delete it" in real["save_promise"]
    assert "wipe" not in demo["save_promise"]
    assert demo["save_promise"] == real["save_promise"]


def test_stateful_endpoints_blocked_in_demo(demo_client):
    blocked = [
        demo_client.get("/api/cases"),
        demo_client.post("/api/cases", json={}),
        demo_client.get("/api/cases/abc123"),
        demo_client.delete("/api/cases/abc123"),
        demo_client.post("/api/complaint-report", json={}),
        demo_client.get("/api/watchlist"),
        demo_client.post("/api/watchlist", json={}),
        demo_client.delete("/api/watchlist/abc123"),
        demo_client.post("/api/watchlist/check"),
        demo_client.get("/api/watchlist/alerts"),
    ]
    for response in blocked:
        assert response.status_code == 403, response.request.url
        assert response.json()["detail"]["details"]["public_demo"] is True


def test_stateful_endpoints_open_when_not_demo(normal_client):
    # Not the demo guard, then. Cases belong to an account, so a caller with no
    # session is told to sign in rather than told the feature is switched off;
    # the point of this test is that the deployment is not blocking it.
    assert normal_client.get("/api/cases").status_code == 401
    assert normal_client.get("/api/watchlist").status_code == 200
    assert normal_client.get("/api/watchlist/alerts").status_code == 200


def test_docs_hidden_in_demo(demo_client, normal_client):
    assert demo_client.get("/docs").status_code == 404
    assert demo_client.get("/openapi.json").status_code == 404
    assert normal_client.get("/openapi.json").status_code == 200


def test_analyze_surface_still_up_in_demo(demo_client):
    assert demo_client.get("/api/health").status_code == 200
    assert demo_client.get("/api/chains").status_code == 200


def test_health_reports_the_trace_state(monkeypatch, tmp_path):
    """A liveness check that only proves the process is up stayed green through
    eight minutes of every visitor being turned away."""

    import time as clock

    from app.api import routes

    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "state.sqlite3"))
    client = TestClient(create_app())

    monkeypatch.setattr(routes, "_trace_state", {"started_at": None, "target": None, "chain": None, "budget_seconds": None})
    idle = client.get("/api/health")
    assert idle.status_code == 200
    body = idle.json()
    assert body["status"] == "ok"
    assert body["busy"] is False
    # The health check also says how many wallet-history rows the instance can
    # see: a cache that stores nothing looks exactly like a cache that works,
    # and this is the one number that tells them apart without a log.
    assert "history_cache_rows" in body
    assert body["history_cache_backend"] in {"sqlite", "postgres"}

    monkeypatch.setattr(
        routes,
        "_trace_state",
        {
            "started_at": clock.monotonic() - 3,
            "target": "0xabc",
            "chain": "ethereum",
            "budget_seconds": 120,
        },
    )
    busy = client.get("/api/health")
    assert busy.status_code == 200
    assert busy.json()["status"] == "busy"
    assert busy.json()["running_seconds"] >= 2

    # Past its budget is not "busy", it is a stuck instance: 503 so a probe
    # that only reads the status code cannot stay green.
    monkeypatch.setattr(
        routes,
        "_trace_state",
        {
            "started_at": clock.monotonic() - 200,
            "target": "0xabc",
            "chain": "ethereum",
            "budget_seconds": 120,
        },
    )
    stuck = client.get("/api/health")
    assert stuck.status_code == 503
    assert stuck.json()["status"] == "stuck"


def test_a_trace_that_outlives_its_budget_is_killed_and_the_slot_comes_back(monkeypatch, tmp_path):
    """The guarantee: the parent owns the clock and the process, so nothing
    inside the analysis can hold the demo past its budget."""

    import time as clock

    from app.api import routes

    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "slot.sqlite3"))
    monkeypatch.setenv("ANALYSIS_TIMEOUT_SECONDS", "5")
    # A child that never answers, which is what a provider retry loop looks
    # like from outside.
    monkeypatch.setenv("SKELF_ANALYSIS_TEST_STALL", "1")
    client = TestClient(create_app())

    started = clock.monotonic()
    response = client.post(
        "/api/analyze",
        json={"target": "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea", "from_block": 16905890, "to_block": 16905894},
    )
    elapsed = clock.monotonic() - started
    assert response.status_code == 504
    detail = response.json()["detail"]
    assert "too large" in detail["message"]
    assert "Narrow the block window" in detail["message"]
    assert elapsed < 20, f"the kill must land at the budget, took {elapsed:.1f}s"
    assert routes._demo_trace_slot.locked() is False, "the slot must come back when the process is killed"
    assert routes._trace_state_snapshot() == {"status": "ok", "busy": False}


def test_the_child_can_read_the_request_it_is_given() -> None:
    """The dump the parent sends must parse as the request the child expects.

    The first version sent derived keys the request forbids, and the child died
    on one of them before reading a transfer: a 500 with no answer, and the
    trace cost a process start to find out.
    """

    from app.api.routes import _child_request_payload
    from app.models.schemas import AnalyzeRequest

    request = AnalyzeRequest(target="0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea", from_block=16905890, to_block=16905894)
    rebuilt = AnalyzeRequest(**_child_request_payload(request))
    assert rebuilt.target == request.target
    assert rebuilt.from_block == request.from_block
    assert rebuilt.to_block == request.to_block
