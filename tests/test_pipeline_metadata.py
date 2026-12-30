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


def test_a_root_whose_single_block_exceeds_the_budget_is_refused() -> None:
    """The one case a bound cannot help: a block of this root alone is too much.

    WETH at a five-thousand-log budget is that case - six thousand transfers in
    one block - and refusing it before the walk is still right. Everything short
    of it is bounded rather than refused, which is the change below.
    """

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
    assert raised.value.details["transfers_in_first_block"] == 6_000
    assert "one block alone is past a budget" in raised.value.message

    class SmallRoot(BigRoot):
        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return [{"i": n} for n in range(10)]

    assert estimate_root_load("ethereum", SmallRoot(), "0xwallet", 100, 104, 5_000) is None


def test_a_root_that_fans_out_is_bounded_on_addresses_not_logs() -> None:
    """WETH in a 51-block window carries few transfers per block but dozens of
    counterparties, and every counterparty is another provider call. The log
    count alone says the trace is fine; the address budget is what limits it,
    and the window is cut to what that budget can answer rather than refused."""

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

    bound = estimate_root_load("ethereum", FanOut(), "0xWETH", 100, 150, 5_000, 400, 15.0, 600.0)

    assert bound is not None
    assert bound.blocks == 20, "400 address reads over 20 counterparties a block is 20 blocks"
    assert "address budget" in bound.message
    assert "narrowed from 51 to 20 blocks" in bound.message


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
    window that then took minutes. Both ends and the middle are read now, and
    the busiest of them is what the bound is built on."""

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

    # 25 logs of budget: the quiet first block would allow the whole window,
    # the busiest block allows two. Two is the answer that shows which was read.
    bound = estimate_root_load("ethereum", QuietStart(), "0xWETH", 100, 104, 25, 400, 15.0, 600.0)

    assert bound is not None
    assert bound.blocks == 2


def test_a_contract_root_is_bounded_by_its_activity_not_by_being_a_contract() -> None:
    """Being a contract says nothing about load.

    WazirX's root is a Safe multisig: a contract that holds value and emits
    almost nothing, at 368 blocks. A rule that refused contract roots past a
    fixed block count would refuse that case. A token contract like WETH is the
    one that needs bounding, and its own measured activity is what bounds it.
    """

    from app.services.pipeline import estimate_root_load

    def topic(address: str) -> str:
        return "0x" + "0" * 24 + address.removeprefix("0x")

    class Multisig:
        """A Safe root: a contract, one transfer in the busiest sampled block."""

        def is_contract(self, address):
            return True

        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return [{"topics": ["0xddf2", topic("0x" + "a" * 40), topic("0x" + "b" * 40)]}]

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    class Token:
        """A token contract: 23 transfers a block, the measured WETH rate."""

        def is_contract(self, address):
            return True

        def get_transfer_logs_for_contract(self, address, from_block, to_block):
            return [
                {"topics": ["0xddf2", topic(f"0x{'a' * 39}{n}"), topic(f"0x{'b' * 39}{n}")]}
                for n in range(23)
            ]

        def get_transfer_logs_for_participant(self, address, from_block, to_block):
            return []

    # WazirX: 368 blocks from the multisig, 20,000 log budget - untouched.
    assert estimate_root_load("ethereum", Multisig(), "0x27fd43", 100, 467, 20_000, 800, 15.0, 600.0) is None

    # WETH-shaped: 1,000 blocks at 23 transfers a block is 23,000 rows, past the
    # same budget, so the window is cut to what fits rather than refused.
    bound = estimate_root_load("ethereum", Token(), "0xWETH", 21000000, 21000999, 20_000, 800, 15.0, 600.0)
    assert bound is not None, "a token root at a thousand blocks has to be bounded, not traced whole"
    assert 0 < bound.blocks < 1_000
    assert "narrowed from 1000 to" in bound.message
    assert ("log budget" in bound.message) or ("address budget" in bound.message)


def test_the_contract_root_cap_cannot_run_on_a_client_without_a_code_read() -> None:
    """The window cap for a contract root needs a code read the live client does not have.

    The cap is applied by looking for ``is_contract`` on the client, and the class
    the pipeline actually uses - ``app.services.web3_client.EthereumClient`` - has
    no such method, so the cap has never engaged on an EVM trace. The method does
    exist in ``app/web3_client.py``, a stale duplicate of the same class that
    nothing imports, which is how a test came to expect it here.

    This pins the present behaviour rather than the intended one: it fails the day
    someone adds the method, which is the day the walk starts treating contract
    roots differently, and that is a change that has to be measured against every
    token trace rather than slipped in with a fix.
    """

    from app.core.config import Settings
    from app.services.web3_client import EthereumClient

    client = EthereumClient(Settings(), rpc_url="http://localhost:8545")

    assert not hasattr(client, "is_contract"), (
        "the live client grew a code read: the contract-root window cap now engages, "
        "so re-measure the trace behaviour before this assertion is relaxed"
    )
