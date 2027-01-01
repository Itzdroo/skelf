from __future__ import annotations

from types import SimpleNamespace

from app.models.schemas import DecodedTransferEvent
from app.services.pipeline import exit_hop_highlight

ROOT = "0x" + "1" * 40
HOP = "0x" + "2" * 40
OTHER = "0x" + "3" * 40


def event(sender: str, recipient: str, amount: float, symbol: str, block: int, index: int = 0) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0x" + "e" * 40,
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address=sender,
        to_address=recipient,
        value_raw=int(amount * 10**6),
        amount=amount,
        token_symbol=symbol,
        decimals=6,
        block_number=block,
        block_timestamp=1_700_000_000,
        tx_hash=f"0x{block:064x}",
        log_index=index,
    )


def hop(amount: float = 4.10465, symbol: str = "GNO") -> SimpleNamespace:
    return SimpleNamespace(
        address=HOP, block_number=20331573, amount=amount, token_symbol=symbol, asset_standard="ERC20"
    )


def test_the_hop_is_named_by_address_and_block_not_by_its_first_amount() -> None:
    # WazirX: the first transfer out was 4.1 GNO and the drain was 5.43 trillion
    # SHIB. A sentence leading with the GNO made a $235M theft read as a rounding
    # error, and the number a buyer checks first has to be the drain.
    events = [
        event(ROOT, HOP, 4.10465, "GNO", 20331573),
        event(ROOT, HOP, 15_298.16, "ETH", 20331578),
        event(ROOT, HOP, 5_433_752_465_343.22, "SHIB", 20331600),
    ]
    line = exit_hop_highlight(hop(), events=events, target=ROOT, dominant="SHIB")
    assert line.startswith(f"Funds first left the traced wallet for {HOP} at block 20331573.")
    # The one figure a buyer checks against the public record comes first.
    assert "received 5,433,752,465,343 SHIB from the traced wallet" in line
    assert "the largest amount that left for it" in line
    assert ", and 2 other assets" in line
    # The lead must not be the smallest transfer, and it must not be a dust list.
    assert "(4.10465 GNO)" not in line
    assert "PAXG" not in line


def test_the_largest_amount_leads_and_the_busiest_asset_is_named_after_it() -> None:
    # Two different facts, and the sentence says both: which asset carried the
    # most, and which one the window is mostly made of.
    events = [event(ROOT, HOP, 1.0, "AAA", 10, index=i) for i in range(3)]
    events.append(event(ROOT, HOP, 999_999.0, "BBB", 11))
    line = exit_hop_highlight(hop(1.0, "AAA"), events=events, target=ROOT)
    assert "received 999,999 BBB" in line, "the largest amount leads"
    assert "The most transferred was AAA, in 3 transfers" in line


def test_transfers_that_did_not_leave_the_root_for_this_hop_are_not_counted() -> None:
    events = [
        event(ROOT, HOP, 10.0, "AAA", 10),
        event(ROOT, OTHER, 5_000.0, "BBB", 11),
        event(OTHER, HOP, 7_000.0, "CCC", 12),
    ]
    line = exit_hop_highlight(hop(10.0, "AAA"), events=events, target=ROOT)
    assert "10 AAA" in line
    assert "BBB" not in line and "CCC" not in line


def test_with_no_events_the_old_sentence_still_names_the_amount() -> None:
    # The TRON path and the unit tests call it without an event list; the hop's
    # own amount is all there is, so it is what gets printed.
    line = exit_hop_highlight(hop(150.0, "USDT"))
    assert line.startswith(f"Funds first left the traced wallet to {HOP} at block 20331573 (150 USDT).")
