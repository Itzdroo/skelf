"""A window that moved tokens and the chain's own coin has to read both.

Bybit lost 401,346 ETH beside 90,375 stETH. The token read found the stETH, and
the native read refused to run because the token read had found something, so 78%
of the value never appeared in a case whose exit hop was still right. These tests
pin the mixed-window read: on by default since a real case hid a coin leg, root
only, and honest about what it did not cover.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.models.schemas import AnalyzeRequest
from app.services import native_transfers
from app.services.native_transfers import NativeTransferCache, NativeTransferProvider
from tests.test_native_transfers import (
    GNO,
    TRANSFER_TOPIC,
    WAZIRX_RECIPIENT,
    WAZIRX_ROOT,
    StubClient,
    StubEtherscan,
    _wazirx_log,
)
from app.services.pipeline import FlowAnalyzer


def _flow(tmp_path, monkeypatch, *, read_root_when_tokens: bool) -> FlowAnalyzer:
    settings = Settings(
        cache_enabled=False,
        ml_history_pages=0,
        persistence_path=tmp_path / "cache.sqlite3",
        analytics_db_path=tmp_path / "analytics.sqlite3",
        native_cache_path=tmp_path / "native.sqlite3",
        native_transfers_enabled=True,
        native_read_root_when_tokens=read_root_when_tokens,
        max_block_range=5,
    )
    flow = FlowAnalyzer(settings)
    flow._clients["ethereum"] = StubClient({WAZIRX_ROOT: [_wazirx_log()]}, settings, {20331573: 1721283563})
    flow._provider_fingerprints["ethereum"] = "test-provider"
    monkeypatch.setattr(flow, "etherscan_for", lambda chain: StubEtherscan())
    provider = NativeTransferProvider(
        NativeTransferCache(tmp_path / "native.sqlite3"),
        pages=2,
        alchemy_rpc_url=None,
        etherscan_api_key=None,
    )
    flow.native_transfers = provider
    flow.ingestion.native_provider = provider
    return flow


def _native_row(address: str) -> dict:
    return {
        "from": address,
        "to": WAZIRX_RECIPIENT,
        "value_wei": 401_346 * 10**18,
        "block_number": 20331573,
        "block_timestamp": 1721283563,
        "tx_hash": "0x" + "ab" * 32,
        "index": 0,
    }


def test_the_mixed_window_read_is_on_by_default() -> None:
    """The Swerve case hid a 37.748 ETH payout because the token read had found
    something and this pass refused to run. The coin leg is real value, so the
    read happens unless a build turns it off."""

    assert Settings().native_read_root_when_tokens is True


def test_a_build_can_still_turn_the_mixed_window_read_off(tmp_path, monkeypatch) -> None:
    """Explicitly off still means off, so a fixture set can pin the old shape."""

    def refuse(*args, **kwargs):
        raise AssertionError("the native read must not run unless the build asks for it")

    flow = _flow(tmp_path, monkeypatch, read_root_when_tokens=False)
    monkeypatch.setattr(native_transfers, "_get_json", refuse)
    monkeypatch.setattr(flow.native_transfers, "_fetch", refuse)

    request = AnalyzeRequest(
        target=WAZIRX_ROOT, from_block=20331571, to_block=20331575, max_depth=1, use_cache=False
    )
    payload = flow.analyze(request)
    assert payload.metadata.native_transfer_count == 0


def test_the_mixed_window_reads_the_traced_wallet_and_says_what_it_missed(tmp_path, monkeypatch) -> None:
    calls: list[tuple[str, int, int]] = []

    def fetch(address, chain, from_block, to_block):
        calls.append((address.lower(), from_block, to_block))
        return native_transfers.NativeFetch(rows=[_native_row(address)], source="stub")

    flow = _flow(tmp_path, monkeypatch, read_root_when_tokens=True)
    monkeypatch.setattr(flow.native_transfers, "_fetch", fetch)

    request = AnalyzeRequest(
        target=WAZIRX_ROOT, from_block=20331571, to_block=20331575, max_depth=1, use_cache=False
    )
    payload = flow.analyze(request)

    # One address, the traced wallet, and no walk past it.
    assert [call[0] for call in calls] == [WAZIRX_ROOT.lower()]
    assert payload.metadata.native_transfer_count == 1
    note = " ".join(payload.metadata.warnings)
    assert "read for the traced wallet only" in note
    assert "floor rather than a whole" in note


def test_a_case_with_tokens_is_not_told_it_found_nothing(tmp_path, monkeypatch) -> None:
    """The "no token transfers and no native ETH movements" sentence printed
    under a case with 46 nodes, 78 links and five ranked wallets, because the
    native pass found nothing and said so without checking the token read."""

    def fetch(address, chain, from_block, to_block):
        return native_transfers.NativeFetch(rows=[], source="stub")

    flow = _flow(tmp_path, monkeypatch, read_root_when_tokens=True)
    monkeypatch.setattr(flow.native_transfers, "_fetch", fetch)

    request = AnalyzeRequest(
        target=WAZIRX_ROOT, from_block=20331571, to_block=20331575, max_depth=1, use_cache=False
    )
    payload = flow.analyze(request)

    text = " ".join(payload.metadata.warnings)
    assert "No token transfers and no native ETH movements" not in text
    assert "native ETH read found no movements" in text
