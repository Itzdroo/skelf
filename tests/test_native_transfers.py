"""A window that moved the chain's own coin has to trace.

The Euler exploit moved 88,752 ETH through transactions that carry no Transfer
log: the root sent thirteen transactions, every one of them with zero value, and
the money moved inside them as internal calls. The trace came back with zero
nodes, and an investigator with a real theft in front of them got an empty page.

These tests drive the real pipeline over a stubbed token client and the real
provider rows, read from the public explorer on 30 December 2026. The other half
of the change is pinned just as hard: a window that did move tokens reads exactly
what it read before, because the native pass only runs when the token read found
nothing at all.
"""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path

import pytest


pytest.importorskip("skelf_ml", reason="the private ranking package is not installed")
from app.core.addressing import EVM_CODEC
from app.core.config import Settings
from app.models.schemas import AnalyzeRequest, TokenMetadata
from app.services import native_transfers
from app.services.native_transfers import (
    NATIVE_ASSET_CONTRACT,
    NATIVE_STANDARD,
    NativeTransferCache,
    NativeTransferProvider,
    alchemy_row,
    explorer_row,
    fetch_etherscan_native,
    native_row_to_event,
)
from app.services.pipeline import FlowAnalyzer
from app.services.web3_client import TRANSFER_TOPIC
from app.services.wallet_history import (
    ALCHEMY_SOURCE,
    BLOCKSCOUT_SOURCE,
    HISTORY_COMPLETE,
    HISTORY_PAGE_CAP,
    HISTORY_READ_ERROR,
)

FIXTURES = Path(__file__).parent / "fixtures"
EULER_ROOT = "0xb2698c2d99ad2c302a95a8db26b08d17a77cedd4"
EULER_ATTACK_CONTRACT = "0x036cec1a199234fc02f72d29e596a09440825f1c"
EULER_ATTACKER_WALLET = "0xb66cd966670d962c227b3eaba30a872dbfb995db"
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
LIDO_POOL = "0xdc24316b9ae028f1497c275eb9192a3ea0f67022"
WAZIRX_ROOT = "0x27fd43babfbe83a81d14665b1a6fb8030a60c9b4"
WAZIRX_RECIPIENT = "0x04b21735e93fa3f8df70e2da89e6922616891a88"
GNO = "0x6810e776880c02933d47db1b9fc05908e5386b96"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


class StubEtherscan:
    def get_contract_abi(self, address: str):
        # None is "no verified source", which is what the live read returns for
        # an unverified token and carries no warning of its own.
        return None


class StubClient:
    """The token side of a trace, stubbed; the native side runs for real."""

    address_codec = EVM_CODEC

    def __init__(
        self,
        logs: dict[str, list[dict]] | None = None,
        settings: Settings | None = None,
        timestamps: dict[int, int] | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.max_block_range = self.settings.max_block_range
        self.max_trace_addresses = 100
        self._logs = {address.lower(): rows for address, rows in (logs or {}).items()}
        self._timestamps = dict(timestamps or {})
        self.deadline = None

    def ensure_connected(self) -> None:
        return None

    def set_deadline(self, deadline) -> None:
        self.deadline = deadline

    def normalize_address(self, address: str) -> str:
        return address.lower()

    def resolve_block_range(self, from_block: int, to_block):
        return int(from_block), int(to_block) if to_block != "latest" else int(from_block)

    def get_transfer_logs_for_contract(self, address: str, from_block: int, to_block: int) -> list[dict]:
        return list(self._logs.get(address.lower(), []))

    def get_transfer_logs_for_participant(self, address: str, from_block: int, to_block: int) -> list[dict]:
        return list(self._logs.get(address.lower(), []))

    def get_transfer_logs_for_transaction(self, tx_hash: str) -> list[dict]:
        return []

    def get_block_timestamp(self, block_number: int) -> int:
        if int(block_number) in self._timestamps:
            return self._timestamps[int(block_number)]
        return 1_700_000_000 + int(block_number) * 12

    def get_token_metadata(self, address: str) -> TokenMetadata:
        return TokenMetadata(contract_address=address, symbol="GNO", decimals=18)

    @staticmethod
    def log_tx_hash(log: dict) -> str:
        return str(log.get("transactionHash", "0x"))

    def take_warnings(self) -> list[str]:
        return []

    def take_truncations(self) -> list:
        return []


def _patch_explorer(monkeypatch: pytest.MonkeyPatch, fixture: dict, *, refuse: bool = False) -> list[tuple]:
    """Answer the account API from a recorded payload, and record what was asked."""

    calls: list[tuple] = []

    def fake_get_json(url: str, *, timeout: float = 20.0) -> dict:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        address = query["address"][0].lower()
        action = query["action"][0]
        calls.append((address, action, int(query["startblock"][0]), int(query["endblock"][0])))
        if refuse:
            return {"status": "0", "message": "NOTOK", "result": "Error! Invalid address"}
        rows = (fixture.get("addresses", {}).get(address) or {}).get(action, [])
        # The account API pages by offset, and a stub that ignored the page would
        # answer every page with the whole list: the duplicate rows then collapse
        # on de-duplication and the test measures the stub instead of the cap.
        page = int(query.get("page", ["1"])[0])
        offset = int(query.get("offset", ["100"])[0])
        return {"status": "1", "message": "OK", "result": rows[(page - 1) * offset : page * offset]}

    monkeypatch.setattr(native_transfers, "_get_json", fake_get_json)
    return calls


def _analyzer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    logs: dict[str, list[dict]] | None = None,
    timestamps: dict[int, int] | None = None,
    native_depth: int = 1,
    max_block_range: int = 5,
    native_enabled: bool = True,
) -> FlowAnalyzer:
    settings = Settings(
        cache_enabled=False,
        ml_history_pages=0,  # no explorer calls from a unit test
        persistence_path=tmp_path / "cache.sqlite3",
        analytics_db_path=tmp_path / "analytics.sqlite3",
        native_cache_path=tmp_path / "native.sqlite3",
        native_max_depth=native_depth,
        native_transfers_enabled=native_enabled,
        # The token-only baseline: these stubs refuse every native call on
        # purpose, so the mixed-window read stays off here. It is on by default in
        # the shipped settings, and tests/test_mixed_window_native.py covers it.
        native_read_root_when_tokens=False,
        max_block_range=max_block_range,
    )
    flow = FlowAnalyzer(settings)
    flow._clients["ethereum"] = StubClient(logs, settings, timestamps)
    flow._provider_fingerprints["ethereum"] = "test-provider"
    monkeypatch.setattr(flow, "etherscan_for", lambda chain: StubEtherscan())
    return flow


def _wire_native(flow: FlowAnalyzer, tmp_path: Path, *, pages: int = 2) -> NativeTransferProvider:
    provider = NativeTransferProvider(
        NativeTransferCache(tmp_path / "native.sqlite3"),
        pages=pages,
        alchemy_rpc_url=None,
        etherscan_api_key=None,
    )
    flow.native_transfers = provider
    flow.ingestion.native_provider = provider
    return provider


def _request(**overrides) -> AnalyzeRequest:
    base = {
        "target": EULER_ROOT,
        "from_block": 16817993,
        "to_block": 16818102,
        "max_depth": 2,
        "use_cache": False,
    }
    base.update(overrides)
    return AnalyzeRequest(**base)


def _wazirx_log() -> dict:
    return {
        "blockNumber": 20331573,
        "address": GNO,
        "topics": [
            TRANSFER_TOPIC,
            "0x" + "0" * 24 + WAZIRX_ROOT.removeprefix("0x"),
            "0x" + "0" * 24 + WAZIRX_RECIPIENT.removeprefix("0x"),
        ],
        "data": hex(4104646231600561000),
        "transactionHash": "0xdc86737cb0d4d9e9196445160adc7495ecca11ebfe17bfaa15092d615bd246d0",
        "logIndex": 687,
    }


# -- the case this exists for -------------------------------------------------


def test_the_euler_root_traces_the_eth_that_left_it(tmp_path, monkeypatch) -> None:
    """110 blocks, thirteen transactions, no transfer log, 88,752 ETH out."""

    fixture = _fixture("native_euler.json")
    calls = _patch_explorer(monkeypatch, fixture)
    flow = _analyzer(tmp_path, monkeypatch)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request())

    assert payload.nodes, "a native-value window used to come back with zero nodes"
    assert payload.metadata.native_transfer_count == 6
    assert payload.metadata.raw_log_count == 0
    # The window that was read is the one the caller asked for: the log cap is
    # about eth_getLogs, and this read is not a log read.
    assert (payload.metadata.from_block, payload.metadata.to_block) == (16817993, 16818102)

    # One transfer, drawn as the wallet-to-transaction link the graph uses.
    theft = [
        link
        for link in payload.links
        if link.value > 80_000 and link.kind == "wallet_to_transaction"
    ]
    assert len(theft) == 1
    assert theft[0].token == "ETH"
    assert theft[0].asset_standard == NATIVE_STANDARD
    assert theft[0].event_type == "native_transfer"
    assert theft[0].contract_address == NATIVE_ASSET_CONTRACT
    assert theft[0].block_number == 16818102
    assert payload.nodes[theft[0].source].id.lower() == EULER_ATTACK_CONTRACT
    paid_to = {
        payload.nodes[link.target].id.lower()
        for link in payload.links
        if link.tx_hash == theft[0].tx_hash and link.kind == "transaction_to_wallet"
    }
    assert paid_to == {EULER_ATTACKER_WALLET}

    # Where the drained ETH came from is in the case too, one hop out.
    paid_by = {
        payload.nodes[link.source].id.lower()
        for link in payload.links
        if link.kind == "wallet_to_transaction"
        and any(
            other.tx_hash == link.tx_hash
            and other.kind == "transaction_to_wallet"
            and payload.nodes[other.target].id.lower() == EULER_ATTACK_CONTRACT
            for other in payload.links
        )
    }
    assert paid_by == {WETH, LIDO_POOL}

    # The root itself paid nothing out in this window: what it has is 8,080 ETH
    # in from the contract it deployed, which is the truth the trace prints.
    root_links = [
        link
        for link in payload.links
        if link.kind == "wallet_to_transaction" and payload.nodes[link.source].id.lower() == EULER_ROOT
    ]
    assert root_links == []
    assert payload.ml_risk is not None and payload.ml_risk.exit_hop is None
    assert any("chain's own coin" in line for line in payload.report.highlights)


def test_native_is_read_one_hop_out_and_no_further(tmp_path, monkeypatch) -> None:
    """A second hop reads the pools' own ETH withdrawals, which is not the case."""

    fixture = _fixture("native_euler.json")
    calls = _patch_explorer(monkeypatch, fixture)
    flow = _analyzer(tmp_path, monkeypatch)
    _wire_native(flow, tmp_path)

    flow.analyze(_request())

    asked = {address for address, _action, _start, _end in calls}
    assert asked == {EULER_ROOT, EULER_ATTACK_CONTRACT}
    assert WETH not in asked and LIDO_POOL not in asked


def test_a_wallet_that_sends_eth_gets_an_exit_hop(tmp_path, monkeypatch) -> None:
    """The Euler root sends nothing, so the shape of a case that does is pinned
    separately: the first hop out is the theft, and it is marked native."""

    victim = "0x" + "1" * 40
    thief = "0x" + "2" * 40
    cash_out = "0x" + "3" * 40
    fixture = {
        "addresses": {
            victim: {
                "txlist": [
                    {
                        "blockNumber": "100",
                        "timeStamp": "1700000000",
                        "hash": "0x" + "a" * 64,
                        "from": victim,
                        "to": thief,
                        "value": str(5 * 10**18),
                        "isError": "0",
                    }
                ],
                "txlistinternal": [],
            },
            thief: {
                "txlist": [],
                "txlistinternal": [
                    {
                        "blockNumber": "101",
                        "timeStamp": "1700000012",
                        "transactionHash": "0x" + "b" * 64,
                        "from": thief,
                        "to": cash_out,
                        "value": str(4 * 10**18),
                        "isError": "0",
                        "type": "call",
                        "index": "1",
                    }
                ],
            },
        }
    }
    _patch_explorer(monkeypatch, fixture)
    flow = _analyzer(tmp_path, monkeypatch, max_block_range=50)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request(target=victim, from_block=100, to_block=110, max_depth=1))

    assert payload.ml_risk is not None
    hop = payload.ml_risk.exit_hop
    assert hop is not None
    assert hop.address.lower() == thief
    assert hop.amount == 5.0
    assert hop.asset_standard == NATIVE_STANDARD
    # The hop is named by address and block, and what left for it is reported per
    # asset: the first transfer out is not the case, so the amount that matters is
    # the one that left for this destination, not the one that happened to be first.
    lead = payload.report.highlights[0]
    assert lead.startswith(f"Funds first left the traced wallet for {thief} at block ")
    assert "that destination received 5 ETH from the traced wallet" in lead
    assert "ETH here is the chain's own coin rather than a token" in lead
    assert "the chain's own coin rather than a token" in payload.report.highlights[0]
    # One hop past the thief is in the case even though only one level was read:
    # the thief's own transfers are what show where the money went next.
    assert any(link.value == 4.0 for link in payload.links)


# -- the case that must not change --------------------------------------------


def test_a_token_window_reads_exactly_what_it_read_before(tmp_path, monkeypatch) -> None:
    """The WazirX case, pinned to the payload the live demo returned on 30 Dec.

    Scope, because it changed on 30 December: this pins what a token window reads
    with the mixed-window native read OFF, which is the default a test builds. The
    deployed demo runs that read ON, so its payload for this case is no longer
    this one - it carries the traced wallet's own coin as well. The ON path is
    covered by tests/test_mixed_window_native.py, which asserts one call to the
    traced wallet and no walk past it. Re-rendering this baseline from the live
    demo would mean pinning a payload these stubs cannot produce, because the
    stubs refuse every native call on purpose.
    """

    baseline = _fixture("wazirx_baseline.json")

    def refuse(*args, **kwargs):
        raise AssertionError(
            "with the mixed-window read off, a token window must not spend a call on the native read"
        )

    monkeypatch.setattr(native_transfers, "_get_json", refuse)
    flow = _analyzer(
        tmp_path, monkeypatch, logs={WAZIRX_ROOT: [_wazirx_log()]}, timestamps={20331573: 1721283563}
    )
    provider = _wire_native(flow, tmp_path)
    monkeypatch.setattr(provider, "_fetch", refuse)

    request = AnalyzeRequest(**baseline["request"], use_cache=False)
    payload = flow.analyze(request)

    nodes = [
        {
            key: getattr(node, key)
            for key in ("id", "subtitle", "detail", "tags", "risk_score", "total_in", "total_out", "role")
        }
        for node in payload.nodes
    ]
    links = [
        {
            key: getattr(link, key)
            for key in (
                "source",
                "target",
                "value",
                "token",
                "contract_address",
                "asset_standard",
                "event_type",
                "timestamp",
                "block_number",
                "tx_hash",
            )
        }
        for link in payload.links
    ]
    assert nodes == baseline["nodes"]
    assert links == baseline["links"]
    assert payload.ml_risk is not None
    assert payload.ml_risk.exit_hop.model_dump() == {
        **baseline["exit_hop"],
        # The exit hop carries the asset standard so one line can say which kind
        # of value it is; on a token case that is the token's own standard.
        "asset_standard": "ERC20",
        # Attribution rides beside the ranking. This case's exit hop is not in
        # the label file, so the hop says nothing about who controls it.
        "entity": None,
        # One asset left for that wallet in that block, so the card has no
        # "one of N" to say. The count is part of the hop since the Relay case
        # headlined a dust token out of twenty-four that left together.
        "assets_in_hop": 1,
    }
    assert payload.report.highlights == baseline["highlights"]
    assert payload.report.key_metrics == baseline["key_metrics"]
    assert payload.metadata.warnings == baseline["warnings"]
    assert payload.metadata.native_transfer_count == 0
    assert {
        key: getattr(payload.metadata, key)
        for key in ("from_block", "to_block", "raw_log_count", "decoded_event_count", "graph_node_count", "graph_link_count", "max_depth")
    } == baseline["metadata"]
    # Every field the baseline recorded must be unchanged. A field the payload
    # gained since is not a change in what this case read, and failing on one
    # would mean a fixture nobody can extend without rewriting recorded data.
    recorded = baseline["coverage"]
    current = payload.coverage.model_dump()
    for key, expected in recorded.items():
        assert current[key] == expected, key
    assert payload.conservation is not None and payload.conservation.token_symbol == baseline["conservation_token"]
    assert payload.trail is not None and payload.trail.token_symbol == baseline["trail_token"]


def test_native_rows_are_never_merged_into_token_rows(tmp_path, monkeypatch) -> None:
    fixture = _fixture("native_euler.json")
    _patch_explorer(monkeypatch, fixture)
    flow = _analyzer(tmp_path, monkeypatch)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request())

    standards = {link.asset_standard for link in payload.links}
    assert standards == {NATIVE_STANDARD}
    assert all(link.event_type == "native_transfer" for link in payload.links)
    assert all(link.token == "ETH" for link in payload.links)
    assert all(node.kind != "transaction" or "native" in node.tags for node in payload.nodes)
    assert any("(native)" in (node.subtitle or "") for node in payload.nodes if node.kind == "transaction")


def test_a_disabled_native_read_leaves_the_case_as_it_was(tmp_path, monkeypatch) -> None:
    _patch_explorer(monkeypatch, _fixture("native_euler.json"))
    flow = _analyzer(tmp_path, monkeypatch, native_enabled=False)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request())

    assert payload.nodes == []
    assert payload.metadata.native_transfer_count == 0


def test_a_refused_native_read_says_so_rather_than_reading_as_quiet(tmp_path, monkeypatch) -> None:
    _patch_explorer(monkeypatch, _fixture("native_euler.json"), refuse=True)
    flow = _analyzer(tmp_path, monkeypatch)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request())

    assert payload.nodes == []
    assert any("could not be completed" in warning for warning in payload.metadata.warnings)


# -- the readers --------------------------------------------------------------


def test_a_failed_transaction_moved_nothing() -> None:
    assert explorer_row({"from": "0xa", "to": "0xb", "value": "5", "isError": "1"}, kind="normal") is None
    assert explorer_row({"from": "0xa", "to": "0xb", "value": "0", "isError": "0"}, kind="normal") is None


def test_a_contract_creation_is_reported_against_the_created_address() -> None:
    row = explorer_row(
        {"from": "0xa", "to": "", "contractAddress": "0xc", "value": "7", "isError": "0"}, kind="normal"
    )
    assert row is not None and row["to"] == "0xc" and row["value_wei"] == 7


def test_two_internal_calls_in_one_transaction_stay_two_rows() -> None:
    first = explorer_row(
        {"from": "0xa", "to": "0xb", "value": "1", "transactionHash": "0x" + "d" * 64, "index": "0", "timeStamp": "1"},
        kind="internal",
    )
    second = explorer_row(
        {"from": "0xa", "to": "0xc", "value": "1", "transactionHash": "0x" + "d" * 64, "index": "1", "timeStamp": "1"},
        kind="internal",
    )
    assert first is not None and second is not None
    assert first["index"] != second["index"]


def test_an_alchemy_native_row_reads_its_raw_value() -> None:
    row = alchemy_row(
        {
            "category": "internal",
            "blockNum": "0x100",
            "hash": "0x" + "e" * 64,
            "from": "0xa",
            "to": "0xb",
            "value": 1.5,
            "rawContract": {"value": "0x14d1120d7b160000"},
            "uniqueId": "0x" + "e" * 64 + ":internal",
            "metadata": {"blockTimestamp": "2023-03-13T09:00:00Z"},
        }
    )
    assert row is not None
    assert row["value_wei"] == 1_500_000_000_000_000_000
    assert row["kind"] == "internal"
    assert row["block_number"] == 256
    assert row["block_timestamp"] > 0


def test_a_native_event_prints_the_chains_own_coin() -> None:
    event = native_row_to_event(
        {"value_wei": 10**18, "from": "0xa", "to": "0xb", "block_number": 1, "tx_hash": "0x" + "f" * 64, "index": 0},
        chain="ethereum",
    )
    assert event is not None
    assert (event.token_symbol, event.amount, event.decimals) == ("ETH", 1.0, 18)
    assert event.asset_standard == NATIVE_STANDARD
    assert event.contract_address == NATIVE_ASSET_CONTRACT


def test_an_unkeyed_etherscan_read_is_disabled_rather_than_asked() -> None:
    result = fetch_etherscan_native("0xa", 1, 2, api_key=None)
    assert result.status == "disabled" and result.rows == []


# -- the provider chain -------------------------------------------------------


def _provider(tmp_path: Path, **kwargs) -> NativeTransferProvider:
    return NativeTransferProvider(
        NativeTransferCache(tmp_path / "native.sqlite3"),
        alchemy_rpc_url=None,
        etherscan_api_key=None,
        **kwargs,
    )


def test_the_public_explorer_is_asked_first_and_a_refusal_falls_through(tmp_path, monkeypatch) -> None:
    def refusing_explorer(address, from_block, to_block, **kwargs):
        return native_transfers.NativeFetch(rows=[], source=BLOCKSCOUT_SOURCE, status=HISTORY_READ_ERROR)

    def answering_alchemy(address, from_block, to_block, **kwargs):
        return native_transfers.NativeFetch(
            rows=[{"value_wei": 5, "from": "0xa", "to": "0xb", "block_number": 1, "tx_hash": "0x" + "1" * 64, "index": 0}],
            source=ALCHEMY_SOURCE,
        )

    provider = _provider(
        tmp_path, blockscout_fetcher=refusing_explorer, alchemy_fetcher=answering_alchemy
    )
    monkeypatch.setattr(provider, "alchemy_ready", lambda chain: True)

    events, fetch = provider.events_for("0xa", "ethereum", 1, 10)

    assert fetch.source == ALCHEMY_SOURCE
    assert fetch.fallback_from == BLOCKSCOUT_SOURCE
    assert len(events) == 1


def test_a_complete_read_is_cached_and_a_refusal_is_not(tmp_path, monkeypatch) -> None:
    calls: list[str] = []

    def answering(address, from_block, to_block, **kwargs):
        calls.append(address)
        return native_transfers.NativeFetch(
            rows=[{"value_wei": 5, "from": "0xa", "to": "0xb", "block_number": 1, "tx_hash": "0x" + "2" * 64, "index": 0}],
            source=BLOCKSCOUT_SOURCE,
        )

    provider = _provider(tmp_path, blockscout_fetcher=answering)
    provider.events_for("0xa", "ethereum", 1, 10)
    provider.events_for("0xa", "ethereum", 1, 10)
    assert calls == ["0xa"], "the second read of the same window must come from the cache"

    def refusing(address, from_block, to_block, **kwargs):
        calls.append(address)
        return native_transfers.NativeFetch(rows=[], source=BLOCKSCOUT_SOURCE, status=HISTORY_READ_ERROR)

    refusing_provider = _provider(tmp_path / "second", blockscout_fetcher=refusing)
    refusing_provider.events_for("0xb", "ethereum", 1, 10)
    refusing_provider.events_for("0xb", "ethereum", 1, 10)
    assert calls.count("0xb") == 2, "a refusal is asked again rather than served for the whole TTL"


def test_a_window_whose_list_was_cut_says_so(tmp_path) -> None:
    def truncated(address, from_block, to_block, **kwargs):
        return native_transfers.NativeFetch(
            rows=[{"value_wei": 5, "from": "0xa", "to": "0xb", "block_number": 1, "tx_hash": "0x" + "3" * 64, "index": 0}],
            source=BLOCKSCOUT_SOURCE,
            status=HISTORY_PAGE_CAP,
        )

    provider = _provider(tmp_path, blockscout_fetcher=truncated)
    events, fetch = provider.events_for("0xa", "ethereum", 1, 10)
    assert fetch.status == HISTORY_PAGE_CAP
    assert len(events) == 1


def test_a_native_case_is_not_ranked_and_says_why(tmp_path, monkeypatch) -> None:
    """Measured on this case: the pools the funds came from scored above the
    wallet they were paid to, so no number is shown rather than a misleading one.
    """

    _patch_explorer(monkeypatch, _fixture("native_euler.json"))
    flow = _analyzer(tmp_path, monkeypatch)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request())

    assert payload.ml_risk is not None
    assert payload.ml_risk.ranking == []
    assert payload.ml_risk.wallets_scored == 0
    assert "No wallet is scored on this case" in payload.ml_risk.note
    # The structural facts the reader does get are still there.
    assert payload.report.protocol_roles or payload.anomalies
    assert payload.wallet_features


# -- the structural order -----------------------------------------------------


def test_the_structural_order_puts_the_thief_above_the_pools(tmp_path, monkeypatch) -> None:
    """Euler: the wallet that took the 88,752 ETH first, the funding pools last."""

    _patch_explorer(monkeypatch, _fixture("native_euler.json"))
    flow = _analyzer(tmp_path, monkeypatch)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request())

    assert payload.ml_risk is not None
    order = payload.ml_risk.structural_order
    assert order, "a native case has to come back with an order, not an empty panel"
    assert order[0].address.lower() == EULER_ATTACKER_WALLET
    assert order[0].role == "holds_value"
    assert round(order[0].received, 4) == round(88752697459828535340019 / 1e18, 4)

    addresses = [row.address.lower() for row in order]
    thief = addresses.index(EULER_ATTACKER_WALLET)
    for pool in (WETH, LIDO_POOL):
        assert addresses.index(pool) > thief, "a funding pool must not sit above the wallet it paid"
        assert order[addresses.index(pool)].role == "funded_the_case"
    assert [row.rank for row in order] == list(range(1, len(order) + 1))
    # The order is a rule, not a score: no row carries one.
    assert all(not hasattr(row, "score") for row in order)
    assert "structural order, not a model score" in payload.report.highlights[0]


def test_an_order_is_never_a_model_score(tmp_path, monkeypatch) -> None:
    _patch_explorer(monkeypatch, _fixture("native_euler.json"))
    flow = _analyzer(tmp_path, monkeypatch)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request())

    assert payload.ml_risk is not None
    assert payload.ml_risk.ranking == []
    assert payload.ml_risk.wallets_scored == 0
    assert "structural" in payload.ml_risk.note
    assert "No wallet is scored" in payload.ml_risk.note


def test_a_case_with_nothing_downstream_says_there_is_nothing_to_order(tmp_path, monkeypatch) -> None:
    """Poly's shape: the exit hop is the attacker wallet and the funds stop there."""

    root = "0x" + "a" * 40
    attacker = "0x" + "b" * 40
    usdc = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
    log = {
        "blockNumber": 12996694,
        "address": usdc,
        "topics": [
            TRANSFER_TOPIC,
            "0x" + "0" * 24 + root.removeprefix("0x"),
            "0x" + "0" * 24 + attacker.removeprefix("0x"),
        ],
        "data": hex(96_400_000 * 10**6),
        "transactionHash": "0x" + "c" * 64,
        "logIndex": 3,
    }
    flow = _analyzer(tmp_path, monkeypatch, logs={root: [log]}, max_block_range=100)
    # A token case never spends a call on the native read, so the provider is a
    # refusal: if it were asked, this test would fail rather than pass quietly.
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request(target=root, from_block=12996659, to_block=12996730, max_depth=2))

    assert payload.ml_risk is not None
    assert payload.ml_risk.exit_hop is not None
    assert payload.ml_risk.exit_hop.address.lower() == attacker
    assert payload.ml_risk.ranking == []
    assert payload.ml_risk.structural_order == []
    assert "no downstream movement to order" in payload.ml_risk.note


def test_one_hop_out_is_capped_and_the_cut_is_reported(tmp_path, monkeypatch) -> None:
    """A pool the first hop touched answers with every withdrawal it made; the
    case keeps what connects to it, the largest of the rest, and says so."""

    root = "0x" + "4" * 40
    pool = "0x" + "5" * 40
    rows = []
    for n in range(150):
        rows.append(
            {
                "blockNumber": str(200 + n),
                "timeStamp": str(1_700_000_000 + n * 12),
                "transactionHash": "0x" + f"{n:064x}",
                "from": pool,
                "to": "0x" + f"{n:040x}",
                "value": str((n + 1) * 10**17),
                "isError": "0",
                "type": "call",
                "index": str(n),
            }
        )
    # One row that connects to the case, small in value and last in the list: it
    # has to survive the cut even though 100 larger rows do not touch the case.
    rows.append(
        {
            "blockNumber": "400",
            "timeStamp": "1700009999",
            "transactionHash": "0x" + "f" * 64,
            "from": pool,
            "to": root,
            "value": "1",
            "isError": "0",
            "type": "call",
            "index": "999",
        }
    )
    fixture = {
        "addresses": {
            root: {
                "txlist": [
                    {
                        "blockNumber": "199",
                        "timeStamp": "1700000000",
                        "hash": "0x" + "9" * 64,
                        "from": root,
                        "to": pool,
                        "value": str(10**18),
                        "isError": "0",
                    }
                ],
                "txlistinternal": [],
            },
            pool: {"txlist": [], "txlistinternal": rows},
        }
    }
    _patch_explorer(monkeypatch, fixture)
    flow = _analyzer(tmp_path, monkeypatch, max_block_range=100)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request(target=root, from_block=199, to_block=410, max_depth=1))

    assert payload.metadata.native_transfer_count == 101, "one row from the root, 100 kept at one hop"
    cut = [warning for warning in payload.metadata.warnings if "the list was cut" in warning]
    assert len(cut) == 1
    assert "151 times" in cut[0] and "100 of those rows" in cut[0]
    # The row that touches the case survived a cut that dropped 51 larger ones.
    assert any(link.value == 1e-18 for link in payload.links)


def test_a_cut_list_makes_the_row_say_its_totals_are_partial(tmp_path, monkeypatch) -> None:
    """The WETH row in the contract-root Euler run: 100 of 1,468 movements kept,
    so its received and sent are partial and the row has to say so."""

    root = "0x" + "6" * 40
    pool = "0x" + "7" * 40
    holder = "0x" + "8" * 40
    rows = [
        {
            "blockNumber": str(300 + n),
            "timeStamp": str(1_700_000_000 + n * 12),
            "transactionHash": "0x" + f"{n:064x}",
            "from": pool,
            "to": root,
            "value": str((n + 1) * 10**18),
            "isError": "0",
            "type": "call",
            "index": str(n),
        }
        for n in range(140)
    ]
    fixture = {
        "addresses": {
            root: {
                "txlist": [
                    {
                        "blockNumber": "299",
                        "timeStamp": "1700000000",
                        "hash": "0x" + "8" * 64,
                        "from": root,
                        "to": pool,
                        "value": str(5 * 10**18),
                        "isError": "0",
                    },
                    {
                        "blockNumber": "299",
                        "timeStamp": "1700000000",
                        "hash": "0x" + "9" * 64,
                        "from": root,
                        "to": holder,
                        "value": str(10**18),
                        "isError": "0",
                    },
                ],
                "txlistinternal": [],
            },
            pool: {"txlist": [], "txlistinternal": rows},
            holder: {"txlist": [], "txlistinternal": []},
        }
    }
    _patch_explorer(monkeypatch, fixture)
    flow = _analyzer(tmp_path, monkeypatch, max_block_range=100)
    _wire_native(flow, tmp_path)

    payload = flow.analyze(_request(target=root, from_block=299, to_block=460, max_depth=1))

    order = {row.address.lower(): row for row in payload.ml_risk.structural_order}
    cut_pool = order[pool]
    assert cut_pool.partial is True
    assert cut_pool.partial_note is not None
    assert "partial" in cut_pool.partial_note.lower()
    # A wallet whose list was not cut carries no partial claim.
    assert order[holder].partial is False and order[holder].partial_note is None


def test_a_refused_native_read_does_not_deny_the_transfers_it_found() -> None:
    """The Swerve corpus case, in one sentence.

    The token read decoded 88 transfers, the provider refused the native read,
    and the warning opened with "No token transfers in this window" over a graph
    built from those transfers. The corpus scorer read that sentence and recorded
    the miss as an empty token read, which is the opposite of what happened.
    """

    from app.services.ingestion import native_warning

    refused_with_transfers = native_warning(
        status=HISTORY_READ_ERROR, raw_logs=88, requested_from=26728078, native_to=26728078
    )
    assert "No token transfers" not in refused_with_transfers
    assert "could not be read" in refused_with_transfers and "refused" in refused_with_transfers

    refused_and_empty = native_warning(status=HISTORY_READ_ERROR, raw_logs=0, requested_from=1, native_to=5)
    assert "No token transfers in this window" in refused_and_empty

    quiet_native_with_transfers = native_warning(status=HISTORY_COMPLETE, raw_logs=88, requested_from=1, native_to=5)
    assert "token transfers above are the case" in quiet_native_with_transfers

    quiet_both = native_warning(status=HISTORY_COMPLETE, raw_logs=0, requested_from=1, native_to=5)
    assert "No token transfers and no native ETH movements" in quiet_both

