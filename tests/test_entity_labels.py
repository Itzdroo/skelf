"""Attribution has to reach the page, not only the data file.

A ranked wallet that is an exchange hot wallet must not read as a suspect, and a
wallet a public source names must say what it is. These tests hold the label
file, the registry that reads it and the wording the page and the report use to
that behaviour, on the shipped file rather than on a fixture, because the
shipped file is what an investigator's case will run against.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.schemas import (
    ExitHop,
    MlRecipient,
    MlRiskAssessment,
    MlWalletRisk,
    RankedDispersalCandidate,
    WalletEntity,
)
from app.services.complaint import ExchangeRegistry
from app.services.entity_labels import (
    KIND_WORDS,
    annotate_assessment,
    annotate_candidates,
    attribution_highlights,
    entity_phrase,
    wallet_entity,
)
from pathlib import Path

REGISTRY_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "exchanges.json"

# One address the shipped file labels, read from the file so the test does not
# hold a second copy of the data.
@pytest.fixture(scope="module")
def registry() -> ExchangeRegistry:
    return ExchangeRegistry(REGISTRY_PATH)


def first_address(registry_file: dict, chain: str, kind: str) -> tuple[str, dict]:
    entry = next(row for row in registry_file["entities"] if row["chain"] == chain and row["kind"] == kind)
    return entry["addresses"][0], entry


@pytest.fixture(scope="module")
def registry_file() -> dict:
    import json

    return json.loads(REGISTRY_PATH.read_text())


def assessment_for(address: str) -> MlRiskAssessment:
    return MlRiskAssessment(
        model_name="risk_model",
        model_version="0.2.0",
        trained_on="public labelled wallets",
        feature_schema_version="v1",
        decision_threshold=0.5,
        note="Ranking signal, not a probability.",
        exit_hop=ExitHop(
            address=address,
            tx_hash="0x" + "1" * 64,
            block_number=16905890,
            amount=100.0,
            token_symbol="USDT",
        ),
        ranking=[
            MlWalletRisk(rank=1, address=address, score=0.91, band="high", explanation="moved value on fast"),
        ],
        recipients=[
            MlRecipient(
                address=address,
                received_from="0x" + "2" * 40,
                amount=10.0,
                token_symbol="USDT",
                block_number=16905891,
                tx_hash="0x" + "3" * 64,
            )
        ],
    )


def test_an_unknown_address_is_left_unlabelled(registry: ExchangeRegistry) -> None:
    assert wallet_entity(registry, "ethereum", "0x" + "9" * 40) is None


def test_a_labelled_address_carries_its_source_and_date(registry: ExchangeRegistry, registry_file: dict) -> None:
    address, entry = first_address(registry_file, "ethereum", "exchange")
    entity = wallet_entity(registry, "ethereum", address)
    assert entity is not None
    assert entity.name == entry["name"]
    assert entity.kind == "exchange"
    assert entity.retrieved_at == entry["retrieved_at"]
    assert entity.source_url.startswith("http")
    assert entity.label == entry["labels"][address]


def test_attribution_lands_on_the_exit_hop_and_every_row(registry: ExchangeRegistry, registry_file: dict) -> None:
    address, entry = first_address(registry_file, "ethereum", "mixer")
    assessment = assessment_for(address)
    annotate_assessment(assessment, registry, "ethereum")
    assert assessment.exit_hop is not None
    assert assessment.exit_hop.entity is not None
    assert assessment.exit_hop.entity.name == entry["name"]
    assert assessment.ranking[0].entity is not None
    assert assessment.ranking[0].entity.kind == "mixer"
    assert assessment.recipients[0].entity is not None


def test_the_score_is_left_alone(registry: ExchangeRegistry, registry_file: dict) -> None:
    """Attribution sits beside the ranking: the number does not move."""

    address, _ = first_address(registry_file, "ethereum", "mixer")
    assessment = assessment_for(address)
    annotate_assessment(assessment, registry, "ethereum")
    assert assessment.ranking[0].score == 0.91
    assert assessment.ranking[0].rank == 1


def test_an_exchange_wallet_is_never_ranked_as_a_suspect(registry: ExchangeRegistry, registry_file: dict) -> None:
    """The set the ranking excludes is the exchange set, and it now covers more.

    Before this change the file held 41 Ethereum exchange wallets. Every address
    the file tags as an exchange is excluded from ranking and stops the exit hop,
    so a hot wallet a case lands on reads as where the money stopped.
    """

    exchanges = registry.addresses("ethereum")
    assert len(exchanges) > 100
    for kind in ("mixer", "bridge", "sanctioned", "scam"):
        assert not (registry.addresses("ethereum", kind) & exchanges)


def test_the_value_ordered_list_is_labelled_too(registry: ExchangeRegistry, registry_file: dict) -> None:
    address, entry = first_address(registry_file, "tron", "sanctioned")
    candidates = [
        RankedDispersalCandidate(
            address=address, rank=1, score=0.5, justification="largest transfer out", hops=1
        )
    ]
    annotate_candidates(candidates, registry, "tron")
    assert candidates[0].entity is not None
    assert candidates[0].entity.kind == "sanctioned"
    assert candidates[0].entity.name == entry["name"]


def test_a_venue_at_the_exit_hop_is_not_called_a_suspect(registry: ExchangeRegistry, registry_file: dict) -> None:
    address, entry = first_address(registry_file, "ethereum", "bridge")
    assessment = assessment_for(address)
    annotate_assessment(assessment, registry, "ethereum")
    lines = attribution_highlights(assessment, registry, "ethereum")
    assert lines
    assert "not a suspect" in lines[0] or "freeze request goes to them" in lines[0]
    assert entry["name"] in lines[0]


def test_a_sanctioned_wallet_says_what_it_is_and_what_a_listing_means(
    registry: ExchangeRegistry, registry_file: dict
) -> None:
    address, entry = first_address(registry_file, "ethereum", "sanctioned")
    assessment = assessment_for(address)
    annotate_assessment(assessment, registry, "ethereum")
    lines = attribution_highlights(assessment, registry, "ethereum")
    joined = " ".join(lines)
    assert entry["name"] in joined
    # A sanctions listing is an order, not a conviction, and the report says so.
    assert "not a court finding" in joined


def test_the_sentence_names_the_source_date(registry: ExchangeRegistry, registry_file: dict) -> None:
    address, entry = first_address(registry_file, "ethereum", "mixer")
    entity = wallet_entity(registry, "ethereum", address)
    assert entity is not None
    phrase = entity_phrase(entity)
    assert entry["name"] in phrase
    assert entry["retrieved_at"] in phrase
    assert KIND_WORDS[entry["kind"]] in phrase


def test_the_label_endpoint_exposes_kind_source_and_date(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "cache.sqlite3"))
    monkeypatch.setenv("ANALYTICS_DB_PATH", str(tmp_path / "analytics.sqlite3"))
    monkeypatch.setenv("ADMIN_KEY", "test-key")
    client = TestClient(create_app())
    response = client.get("/api/exchanges")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] > 0
    assert set(body["kinds"]) & {"exchange", "sanctioned"}
    sample = body["exchanges"][0]
    assert {"address", "name", "chain", "label", "kind", "source_url", "retrieved_at"} <= set(sample)


def test_an_exchange_hot_wallet_never_reaches_the_lists_the_page_renders() -> None:
    """The panel and the case file print `ml_risk.ranking` and `ml_risk.recipients`.

    This runs the real engine on the shipped registry, with a case that pays a
    Binance hot wallet, and asserts the wallet is in neither list. Run with an
    empty exchange set, the same case does put it in the recipients list, which
    is what makes this a test of the exclusion rather than of the fixture.
    """

    from app.models.schemas import DecodedTransferEvent
    from app.services.graph_builder import GraphConstructionFactory
    pytest.importorskip("skelf_ml", reason="the private ranking package is not installed")
    from skelf_ml.engine import MlRiskEngine

    binance = "0x28c6c06298d514db089934071355e5743bf21d60"
    victim = "0x1111111111111111111111111111111111111111"
    hop = "0x4444444444444444444444444444444444444444"
    leaf = "0x5555555555555555555555555555555555555555"
    token = "0x3333333333333333333333333333333333333333"

    def event(sender: str, recipient: str, amount: float, block: int) -> DecodedTransferEvent:
        return DecodedTransferEvent(
            contract_address=token,
            event_type="erc20_transfer",
            asset_standard="ERC20",
            from_address=sender,
            to_address=recipient,
            value_raw=int(amount * 10**6),
            amount=amount,
            token_symbol="USDT",
            decimals=6,
            block_number=block,
            block_timestamp=1_700_000_000 + block,
            tx_hash=f"0x{block:064x}",
            log_index=0,
        )

    events = [
        event(victim, hop, 500, 1),
        event(hop, binance, 400, 2),
        event(hop, leaf, 50, 3),
        event(leaf, "0x6666666666666666666666666666666666666666", 20, 4),
    ]
    graph = GraphConstructionFactory().build(events, max_depth=2)
    engine = MlRiskEngine()
    registry = ExchangeRegistry(REGISTRY_PATH)

    with_registry = engine.assess(graph, events, [], target=victim, exchange_addresses=registry.addresses("ethereum"))
    assert binance not in [row.address.lower() for row in with_registry.ranking]
    assert binance not in [row.address.lower() for row in with_registry.recipients]

    # Without the exchange set the same wallet would be reported to the reader,
    # so the exclusion above is the registry doing work and not the fixture.
    without = engine.assess(graph, events, [], target=victim, exchange_addresses=frozenset())
    assert binance in [row.address.lower() for row in without.recipients]


def test_the_label_travels_in_the_json_the_page_reads(
    registry: ExchangeRegistry, registry_file: dict
) -> None:
    """The chip on the page comes from the payload, so the field must serialize.

    The ranking rows carry `entity`, and the page reads exactly that key. A row
    that carries attribution in memory but drops it from the dump would show a
    chip the JSON export does not contain, which is the same case described two
    different ways.
    """

    address, _entry = first_address(registry_file, "ethereum", "mixer")
    assessment = assessment_for(address)
    annotate_assessment(assessment, registry, "ethereum")
    dumped = assessment.model_dump(mode="json")
    row = dumped["ranking"][0]
    assert "entity" in row
    assert row["entity"] is not None
    assert row["entity"]["kind"] == "mixer"
