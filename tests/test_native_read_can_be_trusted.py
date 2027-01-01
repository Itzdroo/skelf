"""A native read that did not happen may never be reported as a quiet window.

The Swerve corpus case is the reason this file exists. Its labelled wallet was
reached by an internal ETH transfer in the same transaction that drained the
pool, and the tracer held every row of it while the case reported "no transfer
out of it in this window carries on the value that arrived". Four separate
faults produced that sentence: the key the native provider reads, a cache whose
write key was not its read key (so every ask cost two provider calls and the
second ask was rate-limited), a conversion matcher that could not fire on the
case its own docstring describes, and a comparison of wei against ether that
lost the low digits of anything worth following.

Each test here pins one of them, so the sentence cannot come back.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings
from app.services.ingestion import (
    NATIVE_TOKEN,
    VALUE_FOLLOW_MAX_HOPS,
    _follow_value_through_contracts,
    _contract_skip_note,
    match_conversion_hop,
    native_warning,
)
from app.services.native_transfers import (
    HISTORY_COMPLETE,
    HISTORY_PAGE_CAP,
    HISTORY_RATE_LIMITED,
    HISTORY_READ_ERROR,
    NativeFetch,
    NativeTransferCache,
    NativeTransferProvider,
    native_row_to_event,
)
from app.services.pipeline import FlowAnalyzer

POOL = "0x329239599afb305da0a2ec69c58f8a6697f9f88d"
CONTRACT = "0x206e3aa2bb8b340401ff3dd9d030b3727225ca37"
ATTACKER = "0xb929c7215c0ec8ebad5fbf73b1da63bccfff1896"
DAI = "0x6b175474e89094c44da98b954eedeac495271d0f"
SWAP_TX = "0xe5f97a904ff73b805630692cf409c3f0f1029840479f2f866761c067fe1d6fb5"
ETH_MOVED = 37_750_098_754_125_521_179


# --------------------------------------------------------------------------
# 1. either Etherscan key opens the native read
# --------------------------------------------------------------------------


def test_the_native_provider_takes_either_etherscan_key(tmp_path: Path) -> None:
    """ETHERSCAN_API_KEY is what "the Etherscan key" means to whoever sets it.

    Built with only the history key wired, a deployment that set the plain key
    read nothing and said "the provider refused that read".
    """

    settings = Settings(
        cache_enabled=False,
        ml_history_pages=0,
        persistence_path=tmp_path / "cache.sqlite3",
        analytics_db_path=tmp_path / "analytics.sqlite3",
        native_cache_path=tmp_path / "native.sqlite3",
        etherscan_api_key="plain-key",
        etherscan_history_api_key=None,
    )
    flow = FlowAnalyzer(settings)
    assert flow.native_transfers.etherscan_api_key == "plain-key"


# --------------------------------------------------------------------------
# 2. a read is cached under the key it is read by, and a refusal is not cached
# --------------------------------------------------------------------------


def _provider(tmp_path: Path, fetcher) -> tuple[NativeTransferProvider, list[str]]:
    calls: list[str] = []

    def counting(address, from_block, to_block, **kwargs):
        calls.append(address.lower())
        return fetcher(address)

    provider = NativeTransferProvider(
        NativeTransferCache(tmp_path / "native.sqlite3"),
        pages=1,
        alchemy_rpc_url=None,
        etherscan_api_key="key",
        blockscout_bases={},
        etherscan_fetcher=counting,
    )
    return provider, calls


def test_a_second_ask_for_the_same_address_is_a_cache_hit(tmp_path: Path) -> None:
    row = {"from": CONTRACT, "to": ATTACKER, "value_wei": ETH_MOVED, "tx_hash": SWAP_TX, "block_number": 1}
    provider, calls = _provider(
        tmp_path, lambda address: NativeFetch(rows=[row], source="etherscan:eth", status=HISTORY_COMPLETE)
    )

    provider._cached_fetch(CONTRACT, "ethereum", 1, 1)
    provider._cached_fetch(CONTRACT, "ethereum", 1, 1)

    assert calls == [CONTRACT], "a cached read must not spend a second provider call"


def test_a_refused_read_is_asked_again_rather_than_served_from_cache(tmp_path: Path) -> None:
    provider, calls = _provider(
        tmp_path, lambda address: NativeFetch(rows=[], source="etherscan:eth", status=HISTORY_RATE_LIMITED)
    )

    provider._cached_fetch(CONTRACT, "ethereum", 1, 1)
    provider._cached_fetch(CONTRACT, "ethereum", 1, 1)

    assert calls == [CONTRACT, CONTRACT]


# --------------------------------------------------------------------------
# 3. a read that did not finish is never a quiet window
# --------------------------------------------------------------------------


def test_a_rate_limited_native_read_is_reported_as_unavailable_not_empty() -> None:
    with_transfers = native_warning(status=HISTORY_RATE_LIMITED, raw_logs=88, requested_from=1, native_to=1)
    assert "rate-limited that read" in with_transfers
    assert "found no movements" not in with_transfers

    without_transfers = native_warning(status=HISTORY_RATE_LIMITED, raw_logs=0, requested_from=1, native_to=1)
    assert "could not be completed" in without_transfers
    assert "no native ETH movements" not in without_transfers


def test_a_finished_read_still_says_the_native_pass_added_nothing() -> None:
    text = native_warning(status=HISTORY_PAGE_CAP, raw_logs=88, requested_from=1, native_to=1)
    assert "found no movements" in text


class _StubContractClient:
    """A contract whose own token logs are empty, as the attack contract is."""

    def __init__(self, logs: list[dict] | None = None) -> None:
        self.logs = logs or []
        self.settings = type("S", (), {"value_following_through_contracts": True})()
        self.calls: list[str] = []

    def get_transfer_logs_for_contract(self, address, from_block, to_block):
        self.calls.append(address.lower())
        return [dict(log) for log in self.logs]

    def log_tx_hash(self, log):
        return log["transactionHash"]


class _StubNativeProvider:
    """Rows and a status, from whichever read the caller asks for."""

    def __init__(self, rows: list[dict], status: str = HISTORY_COMPLETE) -> None:
        self.rows = rows
        self.status = status
        self.depths: list[int] = []

    def supports(self, chain: str) -> bool:
        return True

    def _fetch(self, address, chain, from_block, to_block):
        return NativeFetch(rows=self.rows, source="etherscan:eth", status=self.status)

    def events_for(self, address, chain, from_block, to_block, *, depth: int = 0):
        self.depths.append(depth)
        events = [
            event
            for event in (native_row_to_event(row, chain=chain, depth=depth) for row in self.rows)
            if event is not None
        ]
        return events, NativeFetch(rows=self.rows, source="etherscan:eth", status=self.status)


def _incoming_dai(tx: str = SWAP_TX) -> dict:
    return {
        "token": DAI,
        "amount": 33_777_050_653_632_481_561_158_080,
        "from": POOL,
        "to": CONTRACT,
        "tx": tx,
    }


def _seen_log_for_incoming() -> dict:
    """One token log so the contract has an incoming value to carry on."""

    return {
        "address": DAI,
        "topics": [
            "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
            "0x" + "0" * 24 + POOL.removeprefix("0x"),
            "0x" + "0" * 24 + CONTRACT.removeprefix("0x"),
        ],
        "data": hex(33_777_050_653_632_481_561_158_080),
        "logIndex": 3,
        "blockNumber": 26728078,
        "transactionHash": SWAP_TX,
    }


def test_a_rate_limited_contract_read_does_not_end_the_trail() -> None:
    client = _StubContractClient()
    provider = _StubNativeProvider([], status=HISTORY_RATE_LIMITED)
    warnings: list[str] = []
    seen = {(SWAP_TX, 3): _seen_log_for_incoming()}

    _follow_value_through_contracts(
        client=client,
        chain="ethereum",
        seen_logs=seen,
        skipped_contracts=[(CONTRACT, 1)],
        from_block=26728078,
        to_block=26728078,
        discovered=set(),
        warnings=warnings,
        native_provider=provider,
        native_events_out=[],
    )

    assert any("could not be read in this window (rate_limited)" in w for w in warnings)
    assert not any("no transfer out of it" in w for w in warnings)


# --------------------------------------------------------------------------
# 4. the conversion hop is the incoming transaction, not a second arrival
# --------------------------------------------------------------------------


def test_the_conversion_hop_uses_the_incoming_transaction_without_an_arrival_row() -> None:
    """The Swerve shape: DAI in, ETH out, and the contract's own logs carry only
    the ETH side. Requiring the arrival among them could never match."""

    parts = [
        {"token": NATIVE_TOKEN, "amount": ETH_MOVED, "from": CONTRACT, "to": ATTACKER, "tx": SWAP_TX},
        {"token": NATIVE_TOKEN, "amount": 5, "from": CONTRACT, "to": "0x" + "66" * 20, "tx": "0xother"},
    ]
    matched = match_conversion_hop(_incoming_dai(), CONTRACT, parts)
    assert [part["to"] for part in matched] == [ATTACKER]


def test_a_part_with_no_hash_still_falls_back_to_the_amount_match() -> None:
    incoming = {"token": DAI, "amount": 1000}
    parts = [
        {"token": DAI, "amount": 1000, "from": "0x" + "44" * 20, "to": CONTRACT, "tx": "0xswap"},
        {"token": NATIVE_TOKEN, "amount": 10, "from": CONTRACT, "to": ATTACKER, "tx": "0xswap"},
    ]
    assert [part["to"] for part in match_conversion_hop(incoming, CONTRACT, parts)] == [ATTACKER]


# --------------------------------------------------------------------------
# 5. the followed edge survives, at the contract's depth and in wei
# --------------------------------------------------------------------------


def test_a_followed_native_edge_keeps_the_contract_depth_and_the_amount() -> None:
    rows = [
        {"from": "0x314ad25e7f8ee69e9ec35ac38e2d5003b0ace69e", "to": CONTRACT, "value_wei": ETH_MOVED,
         "tx_hash": SWAP_TX, "block_number": 26728078, "index": 2},
        {"from": CONTRACT, "to": ATTACKER, "value_wei": ETH_MOVED,
         "tx_hash": SWAP_TX, "block_number": 26728078, "index": 2},
    ]
    client = _StubContractClient()
    provider = _StubNativeProvider(rows)
    warnings: list[str] = []
    native_events: list = []
    seen = {(SWAP_TX, 3): _seen_log_for_incoming()}

    _follow_value_through_contracts(
        client=client,
        chain="ethereum",
        seen_logs=seen,
        skipped_contracts=[(CONTRACT, 2)],
        from_block=26728078,
        to_block=26728078,
        discovered=set(),
        warnings=warnings,
        native_provider=provider,
        native_events_out=native_events,
    )

    assert provider.depths[0] == 2, "the hop is stamped at the contract's own depth"
    assert [event.to_address for event in native_events] == [ATTACKER]
    assert native_events[0].value_raw == ETH_MOVED
    assert native_events[0].depth == 2


def test_a_native_movement_of_thirty_seven_eth_is_not_lost_to_float_precision() -> None:
    """int(event.amount) is ether as a float; a wei comparison is exact."""

    event = native_row_to_event(
        {"from": CONTRACT, "to": ATTACKER, "value_wei": ETH_MOVED, "tx_hash": SWAP_TX, "block_number": 1},
        chain="ethereum",
    )
    assert event is not None
    assert int(event.amount) != ETH_MOVED, "the float form loses the digits, which is the bug"
    assert int(event.value_raw) == ETH_MOVED


# --------------------------------------------------------------------------
# 6. the hop cap is hard and is said out loud
# --------------------------------------------------------------------------


def _incoming_log(to: str, amount: int, tx: str, index: int = 1) -> dict:
    return {
        "address": DAI,
        "topics": [
            "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
            "0x" + "0" * 24 + POOL.removeprefix("0x"),
            "0x" + "0" * 24 + to.removeprefix("0x"),
        ],
        "data": hex(amount),
        "logIndex": index,
        "blockNumber": 1,
        "transactionHash": tx,
    }


def test_the_value_following_cap_is_reported_when_it_stops_the_trail() -> None:
    """Five contracts each carry the value on, and the cap is three."""

    contracts = [("0x" + f"{index:02x}" * 20, 1) for index in range(1, VALUE_FOLLOW_MAX_HOPS + 3)]
    seen: dict = {}
    rows_by_address: dict[str, list[dict]] = {}
    for index, (address, _depth) in enumerate(contracts):
        tx = f"0x{index:064x}"
        seen[(tx, 1)] = _incoming_log(address, 1000 + index, tx)
        rows_by_address[address.lower()] = [
            {"from": address.lower(), "to": "0x" + "77" * 20, "value_wei": 1000 + index,
             "tx_hash": tx, "block_number": 1, "index": 1}
        ]

    class _ConvertingProvider(_StubNativeProvider):
        def _fetch(self, address, chain, from_block, to_block):
            return NativeFetch(rows=rows_by_address.get(address.lower(), []), source="etherscan:eth",
                               status=HISTORY_COMPLETE)

        def events_for(self, address, chain, from_block, to_block, *, depth: int = 0):
            self.depths.append(depth)
            rows = rows_by_address.get(address.lower(), [])
            events = [e for e in (native_row_to_event(row, chain=chain, depth=depth) for row in rows) if e]
            return events, NativeFetch(rows=rows, source="etherscan:eth", status=HISTORY_COMPLETE)

    client = _StubContractClient()
    provider = _ConvertingProvider([])
    warnings: list[str] = []

    _follow_value_through_contracts(
        client=client,
        chain="ethereum",
        seen_logs=seen,
        skipped_contracts=contracts,
        from_block=1,
        to_block=1,
        discovered=set(),
        warnings=warnings,
        native_provider=provider,
        native_events_out=[],
    )

    assert any("hop cap" in w for w in warnings)


# --------------------------------------------------------------------------
# 7. the contract sentence names the chain it is on
# --------------------------------------------------------------------------


def test_the_contract_sentence_names_the_chain() -> None:
    """Main's sentence, kept through the merge: the branch's version was a duplicate."""

    tron = _contract_skip_note("0xabc", "tron")
    assert "a TRON trace follows wallets" in tron

    evm = _contract_skip_note("0xabc", "evm")
    assert "TRON" not in evm
    assert "not walked as a wallet" in evm


# --------------------------------------------------------------------------
# 8. a throttle is asked again once, and then reported if it holds
# --------------------------------------------------------------------------


def test_a_throttled_page_is_asked_again_before_it_is_called_a_refusal(monkeypatch) -> None:
    from app.services import native_transfers

    answers = [
        {"status": "0", "message": "NOTOK", "result": "Max calls per sec rate limit reached (3/sec)"},
        {"status": "1", "message": "OK", "result": [
            {"from": CONTRACT, "to": ATTACKER, "value": str(ETH_MOVED), "hash": SWAP_TX, "blockNumber": "1"}
        ]},
    ]
    asked: list[str] = []

    def fake_get_json(url, *, timeout=20.0):
        asked.append(url)
        return answers[min(len(asked) - 1, len(answers) - 1)]

    monkeypatch.setattr(native_transfers, "_get_json", fake_get_json)
    monkeypatch.setattr(native_transfers.time, "sleep", lambda seconds: None)

    fetch = native_transfers.fetch_etherscan_native(
        CONTRACT, 1, 1, pages=1, api_key="key", base_url="https://example.invalid"
    )
    assert asked[0] == asked[1], "the throttled page is asked again, once"
    assert "txlistinternal" not in asked[1], "the retry is the same page, not the next action"
    assert fetch.status == HISTORY_COMPLETE
    assert {row["to"] for row in fetch.rows} == {ATTACKER}


def test_a_throttle_that_holds_is_a_refusal_and_not_an_empty_window(monkeypatch) -> None:
    from app.services import native_transfers

    def always_throttled(url, *, timeout=20.0):
        return {"status": "0", "message": "NOTOK", "result": "Max calls per sec rate limit reached (3/sec)"}

    monkeypatch.setattr(native_transfers, "_get_json", always_throttled)
    monkeypatch.setattr(native_transfers.time, "sleep", lambda seconds: None)

    fetch = native_transfers.fetch_etherscan_native(
        CONTRACT, 1, 1, pages=1, api_key="key", base_url="https://example.invalid"
    )
    assert fetch.status == HISTORY_RATE_LIMITED
    assert fetch.rows == []
