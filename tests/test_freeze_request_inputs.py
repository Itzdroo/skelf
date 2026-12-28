"""What a freeze request is addressed from.

A letter that names the wrong exchange, or that invents a block number, is worse
than no letter: it goes to a compliance team that cannot act on it. So the
address list the page reads is checked here (the names, the chain filter, the
date the file says its tags were read), and so is the block number the letter
prints beside each transfer.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.schemas import AnalysisMetadata, GraphLink, UseCaseReport
from app.services.complaint import ExchangeRegistry
from app.services.graph_builder import GraphConstructionFactory
from app.services.serializer import D3PayloadSerializer
from tests.conftest import make_event

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "app" / "data" / "exchanges.json"


@pytest.fixture(scope="module")
def registry() -> ExchangeRegistry:
    return ExchangeRegistry(REGISTRY)


def test_listing_keeps_the_address_as_the_file_writes_it(registry: ExchangeRegistry):
    # TRON addresses are base58: lowercasing one produces a different address,
    # so the letter has to print the file's own spelling.
    entries = registry.listing("tron")
    assert entries
    assert any(entry["address"].startswith("T") and entry["address"] != entry["address"].lower() for entry in entries)


def test_listing_filters_by_chain(registry: ExchangeRegistry):
    assert {entry["chain"] for entry in registry.listing("ethereum")} == {"ethereum"}
    assert {entry["chain"] for entry in registry.listing("tron")} == {"tron"}
    assert len(registry.listing()) == len(registry.listing("tron")) + len(registry.listing("ethereum"))


def test_listing_names_the_exchange_and_its_tag(registry: ExchangeRegistry):
    for entry in registry.listing():
        assert entry["name"], entry
        assert registry.name_for(entry["chain"], entry["address"]) == entry["name"]
    assert any(entry["label"] for entry in registry.listing()), "explorer tags should reach the page"


def test_registry_carries_the_date_its_addresses_were_read(registry: ExchangeRegistry):
    assert registry.as_of, "the registry file states when its addresses were read"


@pytest.fixture()
def demo_client(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "demo.sqlite3"))
    return TestClient(create_app())


def test_exchange_list_is_readable_on_the_public_demo(demo_client):
    # The public demo blocks stateful work, but naming an exchange publishes
    # nothing that a block explorer has not already published, and the freeze
    # letter cannot be written without it.
    response = demo_client.get("/api/exchanges")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == len(body["exchanges"]) > 0
    assert body["as_of"]
    assert {"address", "name", "chain", "label"} <= set(body["exchanges"][0])


def test_exchange_list_accepts_a_chain_filter(demo_client):
    body = demo_client.get("/api/exchanges", params={"chain": "tron"}).json()
    assert body["count"] > 0
    assert {entry["chain"] for entry in body["exchanges"]} == {"tron"}


def test_link_carries_the_block_the_transfer_landed_in():
    sender = "0x" + "11" * 20
    receiver = "0x" + "22" * 20
    event = make_event(frm=sender, to=receiver, amount=5.0, block=16905894)

    graph = GraphConstructionFactory().build([event])
    assert list(graph.edges(data=True))[0][2]["block_number"] == 16905894

    report = UseCaseReport(profile="incident_response", title="Test", summary="Test")
    metadata = AnalysisMetadata(
        target=sender,
        target_type="address",
        analysis_profile="incident_response",
        from_block=16905894,
        to_block=16905894,
        max_depth=1,
        raw_log_count=1,
        decoded_event_count=1,
        graph_node_count=2,
        graph_link_count=1,
    )
    payload = D3PayloadSerializer().serialize(graph, anomalies=[], report=report, metadata=metadata)
    assert payload.links
    assert {link.block_number for link in payload.links} == {16905894}


def test_link_block_is_optional_for_payloads_without_one():
    # Older saved cases predate the field; they must still load.
    link = GraphLink(source=0, target=1, value=1.0, tx_hash="0x" + "ab" * 32, token="USDT")
    assert link.block_number is None
