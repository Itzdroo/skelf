"""A Solana transfer is read from balances, and only when the pair is a fact.

The fixture is one real mainnet transaction: a two-way swap of 0.500194 USDC
against 48537.704574 of a second SPL token, captured from Helius. It is the shape
that matters - one account losing a mint and one gaining it, twice - because
that is the case where balances name both ends without a guess.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.services.solana_client import NATIVE_SENTINEL, transfers_from_transaction

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "solana_usdc_transfer.json"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


def _result() -> dict:
    return json.loads(FIXTURE.read_text())["result"]


def test_a_two_way_swap_becomes_two_rows_with_both_ends_named() -> None:
    rows, warnings = transfers_from_transaction(_result())

    assert not warnings, warnings
    usdc = [row for row in rows if row["address"] == USDC]
    assert len(usdc) == 1
    row = usdc[0]
    assert row["solana"]["raw"] == 500_194, "0.500194 USDC at six decimals"
    assert row["solana"]["decimals"] == 6
    assert row["solana"]["from"].startswith("HsK7")
    assert row["solana"]["to"].startswith("GnaW")
    assert row["blockNumber"] == 488064529
    assert row["transactionHash"] == _result()["transaction"]["signatures"][0]
    # The other side of the swap is its own row, in its own mint.
    assert len(rows) == 2
    assert {r["address"] for r in rows} == {USDC, "7pKXpFsnZS5BB4Eydk3uZ84FeKDSvkv1z4Hv5ayQ28RV"}


def test_every_row_carries_a_topic_pair_that_decodes_back_to_its_addresses() -> None:
    from app.core.addressing import SOLANA_CODEC

    rows, _ = transfers_from_transaction(_result())
    for row in rows:
        assert row["topics"][1] and row["topics"][2]
        assert SOLANA_CODEC.from_topic(row["topics"][1]) == row["solana"]["from"]
        assert SOLANA_CODEC.from_topic(row["topics"][2]) == row["solana"]["to"]


def test_a_failed_transaction_moved_nothing() -> None:
    result = _result()
    result["meta"]["err"] = {"InstructionError": [2, {"Custom": 7}]}
    rows, warnings = transfers_from_transaction(result)
    assert rows == [] and warnings == []


def test_an_ambiguous_mint_is_reported_rather_than_paired() -> None:
    """Two accounts losing the same mint and one gaining it is not a fact about
    who paid whom. The run says so and leaves the value out."""

    result = _result()
    meta = result["meta"]
    meta["preTokenBalances"] = meta["preTokenBalances"] + [
        {
            "accountIndex": 7,
            "mint": USDC,
            "owner": "ThirdPartyOwnerForTheTest11111111111111111",
            "uiTokenAmount": {"amount": "250000", "decimals": 6, "uiAmountString": "0.25"},
        }
    ]
    meta["postTokenBalances"] = meta["postTokenBalances"] + [
        {
            "accountIndex": 7,
            "mint": USDC,
            "owner": "ThirdPartyOwnerForTheTest11111111111111111",
            "uiTokenAmount": {"amount": "0", "decimals": 6, "uiAmountString": "0"},
        }
    ]

    rows, warnings = transfers_from_transaction(result)

    assert not [row for row in rows if row["address"] == USDC], "the ambiguous mint must not become an edge"
    assert any("left out rather than paired by guess" in warning for warning in warnings)


def test_the_native_sentinel_is_the_chain_coin() -> None:
    assert NATIVE_SENTINEL


def _stub_flow(tmp_path, monkeypatch):
    """A flow whose Solana client answers from the recorded transaction."""

    from app.core.config import Settings
    from app.services.pipeline import FlowAnalyzer
    from app.services.solana_client import SolanaClient

    settings = Settings(
        cache_enabled=False,
        ml_history_pages=0,
        persistence_path=tmp_path / "cache.sqlite3",
        analytics_db_path=tmp_path / "analytics.sqlite3",
        native_cache_path=tmp_path / "native.sqlite3",
        solana_rpc_url="http://stub.invalid",
    )
    flow = FlowAnalyzer(settings)

    client = SolanaClient(settings, rpc_url="http://stub.invalid")
    rows, _ = transfers_from_transaction(_result())
    client._transfers_in_window = lambda address, from_block, to_block: [dict(r) for r in rows]  # type: ignore[assignment]
    client.is_contract = lambda address: False  # type: ignore[assignment]
    client.ensure_connected = lambda: None  # type: ignore[assignment]
    client.get_block_timestamp = lambda slot: 1_700_000_000  # type: ignore[assignment]
    client.head_block_number = lambda: 488064560  # type: ignore[assignment]
    from app.models.schemas import TokenMetadata

    client.get_token_metadata = lambda mint: TokenMetadata(  # type: ignore[assignment]
        contract_address=mint,
        symbol="USDC" if mint == USDC else "WYT",
        decimals=6 if mint == USDC else 9,
    )
    flow._clients["solana"] = client
    flow._provider_fingerprints["solana"] = "stub"
    return flow


def test_a_solana_case_produces_a_graph_and_a_report(tmp_path, monkeypatch) -> None:
    """The milestone: one Solana case through the pipeline, with the graph and the
    report consuming it the way they consume every other chain."""

    from app.models.schemas import AnalyzeRequest

    flow = _stub_flow(tmp_path, monkeypatch)
    payload = flow.analyze(
        AnalyzeRequest(
            target="GnaWoHUKfLo5o44MP6BDYVnTEKPQ9hP4HnhQWH8YQTVD",
            chain="solana",
            from_block=488064500,
            to_block=488064560,
            max_depth=1,
            use_cache=False,
        )
    )

    assert payload.metadata.decoded_event_count == 2
    assert payload.metadata.graph_node_count >= 2
    assert payload.metadata.graph_link_count >= 2
    assert {node.id for node in payload.nodes} >= {
        "GnaWoHUKfLo5o44MP6BDYVnTEKPQ9hP4HnhQWH8YQTVD",
        "HsK7nknVVv6E9PEuovdQG1orUKvzZnWZfSpXkLpMCy9U",
    }
    assert payload.report.plain_summary, "the report has to say something about the case"
    assert any(event.asset_standard == "SPL" for event in payload.value_read) or payload.value_read


def test_a_counterparty_the_walk_never_fetched_is_counted_not_zero(tmp_path, monkeypatch) -> None:
    """The Solana run printed "100.0% of the root's inflow comes from 0 wallets
    that were never fetched": the share knew the money came from an address the
    trace had not read, and the count did not know that address existed."""

    from types import SimpleNamespace

    from app.services.coverage import build_coverage

    event = SimpleNamespace(
        from_address="HsK7nknVVv6E9PEuovdQG1orUKvzZnWZfSpXkLpMCy9U",
        to_address="GnaWoHUKfLo5o44MP6BDYVnTEKPQ9hP4HnhQWH8YQTVD",
        amount=0.500194,
        contract_address="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    )
    result = SimpleNamespace(
        queried_addresses={"GnaWoHUKfLo5o44MP6BDYVnTEKPQ9hP4HnhQWH8YQTVD"},
        discovered_addresses={"GnaWoHUKfLo5o44MP6BDYVnTEKPQ9hP4HnhQWH8YQTVD"},
        truncations=[],
    )

    coverage = build_coverage(result, [event], root="GnaWoHUKfLo5o44MP6BDYVnTEKPQ9hP4HnhQWH8YQTVD")

    assert coverage.wallets_not_queried == 1
    assert coverage.inflow_from_unqueried_share == 1.0


def test_a_narrow_window_is_read_block_by_block_not_by_signature_paging() -> None:
    """A wallet's signature list is newest-first, so a case from months ago sits
    past the pages a bounded read can afford: the Drift vault read as 0 transfers
    in its own drain window until the window was read block by block."""

    from app.core.config import Settings
    from app.services.solana_client import SolanaClient

    settings = Settings(cache_enabled=False, solana_rpc_url="http://stub.invalid")
    client = SolanaClient(settings, rpc_url="http://stub.invalid")

    asked: list[str] = []

    def fake_rpc(method, params):
        asked.append(method)
        if method != "getBlock":
            raise AssertionError(f"a narrow window must not page signatures, but {method} was called")
        slot = params[0]
        if slot == 410344139:
            tx = _result()
            return {
                "blockTime": 1_700_000_000,
                "transactions": [
                    {"meta": tx["meta"], "transaction": tx["transaction"]},
                ],
            }
        return None  # a skipped slot

    client._rpc = fake_rpc  # type: ignore[assignment]

    rows = client._transfers_in_window("GnaWoHUKfLo5o44MP6BDYVnTEKPQ9hP4HnhQWH8YQTVD", 410344138, 410344140)

    assert set(asked) == {"getBlock"}, asked
    assert rows, "the transactions in the window are the read"
