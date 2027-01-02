"""The root's empty answer is not evidence that the root was quiet.

Every other wallet may end its read on an empty answer: a thin wallet is a
plausible wallet. The root is the one address a case cannot afford to read as
quiet, because the whole trace hangs off it - a source with a gap in its index
turns the subject into a wallet that never moved anything, and nothing in the
document says a second source was never asked.

So the root pays one extra call when its first answer is empty. Only the root,
and only when the answer was empty: the fallback must not become a per-wallet
cost, which is what these tests hold.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.wallet_history import (
    ALCHEMY_SOURCE,
    BLOCKSCOUT_SOURCE,
    ETHERSCAN_SOURCE,
    HISTORY_COMPLETE,
    HistoryBudget,
    HistoryFetch,
    WalletHistoryCache,
    WalletHistoryProvider,
)

ROOT = "0x" + "a" * 40
OTHER = "0x" + "b" * 40


def row(block: int) -> dict:
    """One Blockscout transfer row, in the shape the reader parses."""

    return {
        "block_number": block,
        "timestamp": "2023-11-14T00:00:00Z",
        "transaction_hash": f"0x{block:064x}",
        "log_index": 0,
        "from": {"hash": ROOT},
        "to": {"hash": OTHER},
        "total": {"value": "1000000", "decimals": "6"},
        "token": {"address_hash": "0x" + "d" * 40, "symbol": "USDT", "decimals": "6", "type": "ERC-20"},
    }


class Stub:
    """A source that answers with what it was told to answer with."""

    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = rows or []
        self.calls: list[str] = []

    def __call__(self, address: str, *args, **kwargs) -> HistoryFetch:
        self.calls.append(address)
        return HistoryFetch(rows=self.rows, source="", status=HISTORY_COMPLETE)


def provider(tmp_path: Path, blockscout: Stub, alchemy: Stub, etherscan: Stub, root: str | None = ROOT):
    return WalletHistoryProvider(
        WalletHistoryCache(tmp_path / "history.db"),
        budget=HistoryBudget(pages=2),
        fetcher=blockscout,
        alchemy_fetcher=alchemy,
        alchemy_rpc_url="https://eth-mainnet.g.alchemy.com/v2/key",
        etherscan_fetcher=etherscan,
        etherscan_api_key="key",
        root_address=root,
    )


def test_the_root_reads_again_when_the_first_source_is_empty(tmp_path: Path) -> None:
    blockscout = Stub([])
    alchemy = Stub([row(10), row(11)])
    etherscan = Stub([])
    read = provider(tmp_path, blockscout, alchemy, etherscan).history_with_source(ROOT)

    assert [event.tx_hash for event in read.events] == [row(10)["transaction_hash"], row(11)["transaction_hash"]]
    # The row records both facts: which source answered, and what it answered
    # instead of. One without the other is a wallet read from nowhere.
    assert read.source == ALCHEMY_SOURCE
    assert read.fallback_from == BLOCKSCOUT_SOURCE
    assert BLOCKSCOUT_SOURCE in read.note and ALCHEMY_SOURCE in read.note
    assert "2" in read.note
    assert etherscan.calls == [], "a source that answered with rows ends the chain"


def test_every_source_agreeing_empty_is_said_rather_than_implied(tmp_path: Path) -> None:
    blockscout, alchemy, etherscan = Stub([]), Stub([]), Stub([])
    read = provider(tmp_path, blockscout, alchemy, etherscan).history_with_source(ROOT)

    assert read.events == []
    assert read.status == HISTORY_COMPLETE
    for source in (BLOCKSCOUT_SOURCE, ALCHEMY_SOURCE, ETHERSCAN_SOURCE):
        assert source in read.note, f"{source} agreed and the case does not say so"


def test_a_wallet_that_is_not_the_root_pays_nothing_extra(tmp_path: Path) -> None:
    blockscout = Stub([])
    alchemy = Stub([row(10)])
    read = provider(tmp_path, blockscout, alchemy, Stub([])).history_with_source(OTHER)

    assert read.events == []
    assert alchemy.calls == [], "the extra read is the root's, not every wallet's"


def test_a_root_with_transfers_is_not_read_twice(tmp_path: Path) -> None:
    blockscout = Stub([row(10)])
    alchemy = Stub([])
    read = provider(tmp_path, blockscout, alchemy, Stub([])).history_with_source(ROOT)

    assert len(read.events) == 1
    assert alchemy.calls == []
    assert read.note == ""


def test_the_sentence_survives_the_cache_without_a_second_read(tmp_path: Path) -> None:
    blockscout = Stub([])
    alchemy = Stub([row(10)])
    first = provider(tmp_path, blockscout, alchemy, Stub([]))
    first.history_with_source(ROOT)

    # A second provider over the same file: the read is behind it, and the
    # sentence has to be the same one, or the same case reads two ways
    # depending on whether it was traced inside the TTL.
    def refuse(*args, **kwargs):
        raise AssertionError("a cached case must not go back to the network")

    second = WalletHistoryProvider(
        WalletHistoryCache(tmp_path / "history.db"),
        budget=HistoryBudget(pages=2),
        fetcher=refuse,
        alchemy_fetcher=refuse,
        alchemy_rpc_url="https://eth-mainnet.g.alchemy.com/v2/key",
        root_address=ROOT,
    )
    assert ALCHEMY_SOURCE in second.root_read_note(ROOT)
    read = second.history_with_source(ROOT)
    assert len(read.events) == 1
    assert ALCHEMY_SOURCE in read.note


def test_asking_how_the_root_was_read_never_fetches(tmp_path: Path) -> None:
    def refuse(*args, **kwargs):
        raise AssertionError("asking about a read must not cause one")

    quiet = WalletHistoryProvider(
        WalletHistoryCache(tmp_path / "history.db"),
        budget=HistoryBudget(pages=2),
        fetcher=refuse,
        root_address=ROOT,
    )
    assert quiet.root_read_note(ROOT) == ""
