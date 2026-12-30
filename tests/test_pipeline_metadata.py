"""An analysis has to get all the way to a payload, not just to its parts.

The scoring-view branch shipped a call that put two risk-engine arguments into
the AnalysisMetadata constructor. Every request would have raised TypeError
while building the metadata, and the suite was green because nothing ran
FlowAnalyzer.analyze end to end. These tests drive the real pipeline over a
stubbed client so that a request path which cannot produce a payload fails here
first.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.exceptions import AnalyzerError
from app.models.schemas import AnalyzeRequest, TokenMetadata
from app.services.ingestion import IngestionEngine, IngestionResult
from app.services.pipeline import FlowAnalyzer
from app.services.web3_client import TRANSFER_TOPIC

VICTIM = "0x" + "1" * 40
HOP = "0x" + "2" * 40
LEAF = "0x" + "3" * 40
TOKEN = "0x" + "d" * 40


def _transfer_log(sender: str, recipient: str, amount: int, block: int, index: int) -> dict:
    return {
        "blockNumber": str(block),
        "blockHash": "0x" + "b" * 64,
        "address": TOKEN,
        "topics": [
            TRANSFER_TOPIC,
            "0x" + "0" * 24 + sender[2:],
            "0x" + "0" * 24 + recipient[2:],
        ],
        "data": hex(amount),
        "transactionHash": "0x" + f"{block:064x}",
        "transactionIndex": "0x0",
        "logIndex": str(index),
        "removed": False,
    }


class StubClient:
    """Only what analyze() asks the RPC client for once ingestion is stubbed."""

    from app.core.addressing import EVM_CODEC as address_codec  # noqa: F401

    def ensure_connected(self) -> None:
        return None

    def normalize_address(self, address: str) -> str:
        return address.lower()

    def get_block_timestamp(self, block_number: int) -> int:
        return 1_700_000_000 + int(block_number)

    def get_token_metadata(self, address: str) -> TokenMetadata:
        return TokenMetadata(contract_address=TOKEN, symbol="USDT", decimals=6)


class StubEtherscan:
    def get_contract_abi(self, address: str):
        raise AnalyzerError("no ABI in tests")


@pytest.fixture()
def analyzer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FlowAnalyzer:
    settings = Settings(
        cache_enabled=False,
        ml_history_pages=0,  # no explorer calls from a unit test
        persistence_path=tmp_path / "cache.sqlite3",
        analytics_db_path=tmp_path / "analytics.sqlite3",
    )
    flow = FlowAnalyzer(settings)
    flow._clients["ethereum"] = StubClient()
    flow._provider_fingerprints["ethereum"] = "test-provider"
    monkeypatch.setattr(flow, "etherscan_for", lambda chain: StubEtherscan())
    monkeypatch.setattr(
        flow.ingestion,
        "fetch",
        lambda request, client: IngestionResult(
            raw_logs=[
                _transfer_log(VICTIM, HOP, 100_000_000, 100, 0),
                _transfer_log(HOP, LEAF, 95_000_000, 101, 1),
            ],
            warnings=[],
        ),
    )
    return flow


def _request(**overrides) -> AnalyzeRequest:
    base = {"target": VICTIM, "from_block": 100, "to_block": 101, "use_cache": False}
    base.update(overrides)
    return AnalyzeRequest(**base)


def test_an_analysis_reaches_a_serialised_payload(analyzer: FlowAnalyzer) -> None:
    payload = analyzer.analyze(_request())

    assert payload.metadata.raw_log_count == 2
    assert payload.metadata.decoded_event_count == 2
    assert payload.metadata.chain == "ethereum"
    assert payload.metadata.target == VICTIM
    assert payload.report is not None
    assert payload.nodes and payload.links


def test_the_risk_assessment_is_attached_to_the_payload(analyzer: FlowAnalyzer) -> None:
    payload = analyzer.analyze(_request())

    assert payload.ml_risk is not None
    assert payload.ml_risk.model_version
    assert payload.ml_risk.exit_hop is not None
    # The note is the string the UI and the API print next to the ranking, so it
    # has to survive the pipeline rather than only the engine's own tests.
    assert payload.ml_risk.note


def test_the_metadata_rejects_arguments_it_does_not_declare(analyzer: FlowAnalyzer) -> None:
    """Guards the exact failure the branch shipped: stray engine arguments.

    AnalysisMetadata forbids extra fields, so passing the risk engine's wiring
    into it raises instead of being silently ignored. This test states that
    contract, so a future edit that moves those arguments back fails loudly.
    """

    from app.models.schemas import AnalysisMetadata

    payload = analyzer.analyze(_request())
    metadata = payload.metadata
    for name in ("history_provider", "widen_limit"):
        assert name not in metadata.model_dump()
        with pytest.raises(Exception):
            AnalysisMetadata(**{**metadata.model_dump(), name: object()})


def test_a_budget_that_has_run_out_stops_the_trace() -> None:
    from app.core.exceptions import AnalysisTimeoutError
    from app.services.pipeline import AnalysisBudget

    budget = AnalysisBudget(0)
    with pytest.raises(AnalysisTimeoutError) as raised:
        budget.check("the walk")
    assert raised.value.status_code == 504
    assert raised.value.details["stage"] == "the walk"


def test_an_oversized_root_is_refused_before_the_walk() -> None:
    """WETH as a root held the demo's only trace slot for over eight minutes.
    One block of the window is enough to refuse it in a second."""

    from app.core.exceptions import AnalysisTooLargeError
    from app.services.pipeline import estimate_root_load

    class BigRoot:
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return [{"i": n} for n in range(6_000)]

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    with pytest.raises(AnalysisTooLargeError) as raised:
        estimate_root_load("ethereum", BigRoot(), "0xWETH", 100, 104, 5_000)
    assert raised.value.status_code == 422
    assert raised.value.details["estimated_transfers"] == 30_000
    assert "Narrow the block window" in raised.value.message

    class SmallRoot(BigRoot):
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return [{"i": n} for n in range(10)]

    estimate_root_load("ethereum", SmallRoot(), "0xwallet", 100, 104, 5_000)


def test_a_root_that_fans_out_is_refused_on_addresses_not_logs() -> None:
    """WETH in a 51-block window carries few transfers per block but dozens of
    counterparties, and every counterparty is another provider call. The log
    count alone said the trace was fine while it held the demo for minutes."""

    from app.core.exceptions import AnalysisTooLargeError
    from app.services.pipeline import estimate_root_load

    def topic(address: str) -> str:
        return "0x" + "0" * 24 + address.removeprefix("0x")

    class FanOut:
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            # 15 transfers over 20 distinct counterparties per block: 765
            # transfers over a 51-block window is under the log budget, while
            # 1,020 address reads is well over the address budget.
            return [
                {"topics": ["0xddf2", topic(f"0x{'a' * 39}{n}"), topic(f"0x{'b' * 39}{n}")]}
                for n in range(15)
            ]

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    with pytest.raises(AnalysisTooLargeError) as raised:
        estimate_root_load("ethereum", FanOut(), "0xWETH", 100, 150, 5_000, 400)
    assert raised.value.details["estimated_transfers"] == 765
    assert raised.value.details["addresses_in_first_block"] == 20
    assert raised.value.details["estimated_addresses"] == 1_020


def test_a_root_too_slow_to_probe_is_refused_without_the_walk() -> None:
    """A root whose own activity takes longer than the probe budget to read is
    too large whatever its counts say, and the refusal has to arrive before the
    walk rather than after the request has spent its whole budget waiting."""

    import time

    from app.core.exceptions import AnalysisTooLargeError
    from app.services.pipeline import estimate_root_load

    class Slow:
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            time.sleep(0.25)
            return []

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    with pytest.raises(AnalysisTooLargeError) as raised:
        estimate_root_load("ethereum", Slow(), "0xWETH", 100, 150, 5_000, 400, 0.1)
    assert raised.value.details["probe_seconds"] >= 0.2
    assert raised.value.details["blocks"] == 51


def test_a_quiet_first_block_does_not_hide_a_busy_window() -> None:
    """The sampled block was empty for WETH and the guard waved through a
    window that then took minutes. Both ends and the middle are read now."""

    from app.core.exceptions import AnalysisTooLargeError
    from app.services.pipeline import estimate_root_load

    def topic(address: str) -> str:
        return "0x" + "0" * 24 + address.removeprefix("0x")

    class QuietStart:
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            if from_block == 100:
                return []
            return [
                {"topics": ["0xddf2", topic(f"0x{'c' * 39}{n}"), topic(f"0x{'d' * 39}{n}")]}
                for n in range(10)
            ]

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    with pytest.raises(AnalysisTooLargeError) as raised:
        estimate_root_load("ethereum", QuietStart(), "0xWETH", 100, 150, 5_000, 400)
    assert raised.value.details["addresses_in_first_block"] == 20


def test_a_contract_root_is_bounded_by_its_window() -> None:
    """A token contract at a thousand blocks is the case that walked past every
    estimate: its activity grows with the window, so the window is what is
    capped."""

    from app.core.exceptions import AnalysisTooLargeError
    from app.services.pipeline import estimate_root_load

    class Token:
        def is_contract(self, address):
            return True

        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return []

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    with pytest.raises(AnalysisTooLargeError) as raised:
        estimate_root_load("ethereum", Token(), "0xWETH", 21000000, 21001000, 5_000, 400, 15.0, 200)
    assert raised.value.status_code == 422
    assert raised.value.details["blocks"] == 1_001
    assert raised.value.details["contract_root_max_blocks"] == 200

    # A wallet root of the same width is refused on the address estimate
    # instead, which is the bound a wallet has: one read per address.
    class Wallet(Token):
        def is_contract(self, address):
            return False

    with pytest.raises(AnalysisTooLargeError) as wallet_raised:
        estimate_root_load("ethereum", Wallet(), "0xwallet", 21000000, 21001000, 5_000, 400, 15.0, 200)
    assert "contract_root_max_blocks" not in wallet_raised.value.details
    assert wallet_raised.value.details["estimated_addresses"] == 1_001


def test_a_failed_code_read_is_reported_not_swallowed(caplog) -> None:
    """A code read that fails turns the contract-root window cap off. That is
    the right way to fail for the trace, but it must not be silent: the last
    one was, and the cap looked broken from outside."""

    import logging

    from app.core.exceptions import RpcQueryError
    from app.services.web3_client import EthereumClient

    client = EthereumClient(Settings(), rpc_url="http://localhost:8545")

    def fail(operation, action):
        raise RpcQueryError("provider said no", details={})

    client._rpc_call = fail  # type: ignore[method-assign]
    with caplog.at_level(logging.WARNING, logger="app.services.web3_client"):
        assert client.is_contract("0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2") is False
    assert "contract_check_failed" in caplog.text
    assert "RpcQueryError" in caplog.text


def test_a_case_that_would_not_finish_in_the_slot_is_refused_in_seconds() -> None:
    """The slot is made of seconds, so the estimate that protects it is in seconds.

    A 21-block window at depth two, with history widening on, is thousands of
    provider calls even when its log count and its one-hop address count both fit
    their budgets. That case ran 115.8s of a 120s slot on the live demo while both
    of those budgets said it was fine, so the estimate now multiplies the calls by
    the observed latency and refuses before the walk starts.
    """

    from app.core.exceptions import AnalysisTooLargeError
    from app.services.pipeline import estimate_root_load

    def topic(address: str) -> str:
        return "0x" + "0" * 24 + address.removeprefix("0x")

    class Busy:
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return [
                {"topics": ["0xddf2", topic(f"0x{'a' * 39}{n}"), topic(f"0x{'b' * 39}{n}")]}
                for n in range(8)
            ]

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    with pytest.raises(AnalysisTooLargeError) as raised:
        estimate_root_load(
            "ethereum", Busy(), "0xwallet", 100, 120, 5_000, 400, 15.0, 200,
            depth=2, widen_pages=2, widen_wallets=25, seconds_budget=90.0,
        )
    details = raised.value.details
    assert details["estimated_seconds"] > 90
    assert details["depth"] == 2
    assert details["blocks_that_fit"] >= 1
    assert "seconds" in str(raised.value)
    assert "Narrow the block window" in str(raised.value)


def test_a_quiet_case_at_the_same_shape_still_passes() -> None:
    from app.services.pipeline import estimate_root_load

    class Quiet:
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return []

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    estimate_root_load(
        "ethereum", Quiet(), "0xwallet", 100, 120, 5_000, 400, 0.1, 200,
        depth=2, widen_pages=2, widen_wallets=25, seconds_budget=90.0,
    )
