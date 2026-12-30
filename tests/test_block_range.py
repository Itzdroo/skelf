from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.exceptions import RpcQueryError
from app.models.schemas import AnalyzeRequest
from app.services.ingestion import IngestionEngine, IngestionResult
from app.services.web3_client import EthereumClient

ADDR = "0x" + "ab" * 20


def make_request(**overrides) -> AnalyzeRequest:
    base = {"target": ADDR, "from_block": 100}
    base.update(overrides)
    return AnalyzeRequest(**base)


def test_empty_to_block_defaults_to_latest():
    assert make_request(to_block="").to_block == "latest"
    assert make_request(to_block="   ").to_block == "latest"
    assert make_request(to_block="latest").to_block == "latest"
    assert make_request(to_block="250").to_block == 250


def test_block_range_capped_with_warning():
    settings = Settings(max_block_range=5)

    class FakeClient:
        def __init__(self):
            self.settings = settings
            self.max_block_range = settings.max_block_range
            self.max_block_range = settings.max_block_range
            self.seen = None

        def resolve_block_range(self, from_block, to_block):
            return from_block, 200

    client = FakeClient()
    engine = IngestionEngine()

    captured = {}

    def fake_trace(**kwargs):
        captured.update(kwargs)
        return IngestionResult(raw_logs=[])

    engine._trace_address = fake_trace
    result = engine.fetch(make_request(to_block=200), client)
    assert captured["to_block"] == 104  # 100 + 5 - 1
    assert any("capped to 5 blocks" in warning for warning in result.warnings)


def test_block_range_within_cap_not_clamped():
    settings = Settings(max_block_range=10)

    class FakeClient:
        def __init__(self):
            self.settings = settings
            self.max_block_range = settings.max_block_range

        def resolve_block_range(self, from_block, to_block):
            return from_block, 104

    engine = IngestionEngine()
    captured = {}
    engine._trace_address = lambda **kwargs: (captured.update(kwargs) or IngestionResult(raw_logs=[]))
    result = engine.fetch(make_request(to_block=104), FakeClient())
    assert captured["to_block"] == 104
    assert not any("capped" in warning for warning in result.warnings)


def test_log_fetch_error_message_guides_user(monkeypatch):
    settings = Settings()
    client = EthereumClient(settings, rpc_url="http://localhost:8545")

    def fail(operation, action):
        raise RpcQueryError("RPC failed while attempting to fetch transfer logs", details={"error": "boom"})

    monkeypatch.setattr(client, "_rpc_call", fail)
    with pytest.raises(RpcQueryError) as excinfo:
        client._get_logs_in_range(start_block=100, end_block=100, topics=[], filter_address=None)
    assert "narrower From/To block window" in excinfo.value.message


def test_reversed_range_is_a_caller_error_not_a_gateway_failure():
    """A range that ends before it starts is the request's mistake.

    It used to carry RpcQueryError, which is a 502, so a reversed range read as
    the provider failing. Both clients now answer it with InvalidRangeError.
    """

    from app.core.exceptions import InvalidRangeError
    from app.services.tron_client import TronClient

    settings = Settings()
    clients = [EthereumClient(settings), TronClient(settings)]
    for client in clients:
        with pytest.raises(InvalidRangeError) as caught:
            client.resolve_block_range(200, 100)
        assert caught.value.status_code == 422
        assert "to_block must be greater than or equal to from_block" in caught.value.message
        assert caught.value.details == {"from_block": 200, "to_block": 100}


def test_an_api_refusal_keeps_the_range_message_and_status(monkeypatch):
    """The 422 survives the route's error mapping, with its message intact."""

    from fastapi.testclient import TestClient

    from app.core.exceptions import InvalidRangeError
    from app.main import create_app

    monkeypatch.setenv("SKELF_ANALYSIS_INPROCESS", "1")

    class Analyzer:
        def __init__(self, settings):
            self.settings = settings

        def analyze(self, request, budget=None):
            raise InvalidRangeError(
                "to_block must be greater than or equal to from_block",
                details={"from_block": 200, "to_block": 100},
            )

    app = create_app()
    with TestClient(app) as http:
        http.app.state.analyzer = Analyzer(Settings())
        response = http.get(
            "/api/analyze",
            params={"target": ADDR, "from_block": 200, "to_block": 100, "chain": "ethereum"},
        )
    assert response.status_code == 422, response.text
    # The sentence a buyer reads, not the internal field name: it says which way
    # round the window is and what to do about it.
    message = response.json()["detail"]["message"]
    assert "The from block is after the to block" in message
    assert "Swap the two" in message
    assert response.json()["detail"]["details"] == {"from_block": 200, "to_block": 100}


def test_a_second_trace_on_the_demo_gets_a_sentence_not_a_502(monkeypatch, tmp_path):
    """One trace at a time on the shared demo, and the second visitor is told why."""

    from fastapi.testclient import TestClient

    from app.api import routes
    from app.main import create_app

    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "demo.sqlite3"))

    class Analyzer:
        settings = Settings(public_demo=True)

        def analyze(self, request):
            raise AssertionError("the busy guard should answer before the trace starts")

    app = create_app()
    assert routes._demo_trace_slot.acquire(blocking=False)
    try:
        with TestClient(app) as http:
            http.app.state.analyzer = Analyzer()
            response = http.get(
                "/api/analyze",
                params={"target": ADDR, "from_block": 100, "to_block": 104, "chain": "ethereum"},
            )
    finally:
        routes._demo_trace_slot.release()

    assert response.status_code == 503, response.text
    assert response.headers.get("retry-after") == "120"
    assert response.json()["detail"]["message"] == routes.DEMO_BUSY_MESSAGE
