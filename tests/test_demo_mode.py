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
    assert demo_client.get("/api/demo-status").json() == {"public_demo": True}
    assert normal_client.get("/api/demo-status").json() == {"public_demo": False}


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
    # Read-only listing endpoints work without touching the chain.
    assert normal_client.get("/api/cases").status_code == 200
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
    assert idle.json() == {"status": "ok", "busy": False}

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


def test_a_timed_out_trace_releases_the_slot(monkeypatch, tmp_path):
    """An aborted run must give the demo back, or one oversized root keeps
    every visitor out until the instance restarts."""

    from app.api import routes
    from app.core.exceptions import AnalysisTimeoutError
    from app.services.pipeline import FlowAnalyzer

    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "slot.sqlite3"))
    client = TestClient(create_app())

    def explode(self, request, budget=None):
        raise AnalysisTimeoutError("too slow", details={"stage": "the walk"})

    monkeypatch.setattr(FlowAnalyzer, "analyze", explode)
    first = client.post(
        "/api/analyze",
        json={"target": "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea", "from_block": 16905890, "to_block": 16905894},
    )
    assert first.status_code == 504
    assert "too slow" in first.json()["detail"]["message"]
    assert routes._demo_trace_slot.locked() is False, "the slot must come back when a run is aborted"

    # And the next visitor is served rather than told the demo is busy.
    def payload(self, request, budget=None):
        raise AnalysisTimeoutError("again", details={})

    second = client.post(
        "/api/analyze",
        json={"target": "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea", "from_block": 16905890, "to_block": 16905894},
    )
    assert second.status_code == 504, "a second request must reach the analyzer, not the busy message"
