"""The value-coverage measurement: what it counts, and that its denominators exist."""

from __future__ import annotations

import sys
from pathlib import Path

from app.models.schemas import DecodedTransferEvent

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from value_coverage import coverage_rows, load_cases, read_totals  # noqa: E402


def transfer(symbol: str, amount: float) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0x" + "33" * 20,
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address="0x" + "11" * 20,
        to_address="0x" + "22" * 20,
        value_raw=int(amount * 10**6),
        amount=amount,
        token_symbol=symbol,
        decimals=6,
        block_number=1,
        block_timestamp=1,
        tx_hash="0x" + "ab" * 32,
        log_index=0,
    )


def test_totals_are_kept_per_asset_in_the_asset_own_units() -> None:
    totals = read_totals([transfer("SHIB", 2.0), transfer("SHIB", 3.0), transfer("ETH", 1.5)])
    assert totals == {"SHIB": 5.0, "ETH": 1.5}


def test_a_case_without_a_published_asset_reports_no_rows() -> None:
    case = {"id": "kucoin", "published": []}
    assert coverage_rows(case, {"USDT": 10.0}) == []


def test_a_fully_read_asset_is_a_hundred_percent() -> None:
    case = {"id": "euler", "published": [{"symbol": "ETH", "amount": 96832}]}
    rows = coverage_rows(case, {"ETH": 96832.0})
    assert rows[0]["coverage"] == 1.0


def test_an_unread_asset_is_zero_rather_than_missing() -> None:
    # A shortfall has to appear as 0%, not vanish from the table: the absent row
    # is the one a reader would take as "nothing to read".
    case = {"id": "bybit", "published": [{"symbol": "ETH", "amount": 401346.77}]}
    rows = coverage_rows(case, {"stETH": 90375.5})
    assert rows[0]["read"] == 0.0
    assert rows[0]["coverage"] == 0.0


def test_every_case_has_either_a_window_or_a_reason_it_has_none() -> None:
    cases = load_cases()
    assert len(cases) == 10
    for case_id, case in cases.items():
        if case.get("root"):
            assert case.get("from_block") and case.get("to_block"), case_id
        else:
            assert case.get("note"), f"{case_id} has no root and no note saying why"


def test_the_payload_carries_what_the_trace_read_per_asset() -> None:
    from app.services.pipeline import value_read_rows

    rows = value_read_rows([transfer("SHIB", 2.0), transfer("SHIB", 3.0), transfer("ETH", 1.5)])
    by_symbol = {row.token_symbol: row for row in rows}
    assert by_symbol["SHIB"].transfer_count == 2
    assert by_symbol["SHIB"].amount == 5.0
    assert by_symbol["ETH"].amount == 1.5
    # Largest by amount first, so the asset that matters is the one at the top.
    assert rows[0].token_symbol == "SHIB"


def test_the_numerator_can_be_restricted_to_what_left_the_root() -> None:
    # A gross flow is not a loss: Euler's window carries 88,752 ETH out and
    # another 88,752 in from the pools that funded it, so summing everything
    # reports 200% of a loss.
    root = "0x" + "11" * 20
    pool = "0x" + "99" * 20
    outbound = transfer("ETH", 10.0)
    inbound = transfer("ETH", 10.0)
    outbound.from_address, outbound.to_address = root, pool
    inbound.from_address, inbound.to_address = pool, root

    assert read_totals([outbound, inbound]) == {"ETH": 20.0}
    assert read_totals([outbound, inbound], root=root) == {"ETH": 10.0}


def test_every_case_says_whether_it_is_held_out_and_why() -> None:
    cases = load_cases()
    for case_id, case in cases.items():
        assert "held_out" in case, case_id
        assert case.get("held_out_reason"), case_id
    # The working cases are named, so a fix cannot quietly be tuned against a
    # held-out one and still call it a holdout.
    working = {case_id for case_id, case in cases.items() if case["held_out"] is False}
    assert working == {"wazirx", "euler", "bybit"}


def test_a_cut_window_says_how_much_it_hid_and_why() -> None:
    """The two reasons are different admissions and are never merged.

    A window our own cap cut is not the same as a window a provider refused, and
    a reader deciding whether to trust a total needs to know which happened.
    """

    from types import SimpleNamespace

    from app.services.coverage import _window_cut

    capped = _window_cut(SimpleNamespace(blocks_requested=368, blocks_read_for_tokens=5, blocks_not_read_reason="cap"))
    assert capped["blocks_not_read"] == 363
    assert capped["blocks_not_read_reason"] == "cap"
    assert "caps a trace" in capped["window_cut_note"]

    refused = _window_cut(
        SimpleNamespace(blocks_requested=368, blocks_read_for_tokens=0, blocks_not_read_reason="provider")
    )
    assert refused["blocks_not_read_reason"] == "provider"
    assert "provider refused" in refused["window_cut_note"]

    whole = _window_cut(SimpleNamespace(blocks_requested=23, blocks_read_for_tokens=23, blocks_not_read_reason="none"))
    assert whole["blocks_not_read"] == 0
    assert whole["window_cut_note"] is None
