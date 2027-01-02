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


def test_the_hop_is_named_by_address_and_block_and_leads_with_the_drain() -> None:
    # WazirX: the first transfer out was 4.1 GNO and the drain was 5.43 trillion
    # SHIB. A sentence leading with the GNO made a $235M theft read as a rounding
    # error, so the drain figure leads. It leads as a count of units in one asset,
    # not as a value: this payload has no price, and 5.43 trillion SHIB beside
    # 15,298 ETH is two units, not two amounts of money.
    events = [
        event(ROOT, HOP, 4.10465, "GNO", 20331573),
        event(ROOT, HOP, 15_298.16, "ETH", 20331578),
        event(ROOT, HOP, 5_433_752_465_343.22, "SHIB", 20331600),
    ]
    line = exit_hop_highlight(hop(symbol="SHIB"), events=events, target=ROOT, dominant="SHIB")
    assert line.startswith(f"Funds first left the traced wallet for {HOP} at block 20331573.")
    assert "received 3 assets from the traced wallet" in line
    # The figure a buyer checks against the public record comes first.
    assert "The biggest by unit count is 5,433,752,465,343 SHIB" in line
    # And the sentence defines the comparison in the same breath, before a reader
    # can take it as money.
    assert "which is a count of SHIB and not a value" in line
    assert "not comparable with the other 2" in line
    # The old phrasing that compared assets is gone, and the lead is not the
    # smallest transfer.
    assert "the largest amount that left for it" not in line
    assert "(4.10465 GNO)" not in line

def test_the_other_assets_are_counted_and_the_lead_says_what_it_measures() -> None:
    # Three small transfers in AAA and one large one in BBB. The lead is the
    # largest number in its own units - BBB - and the sentence says that is a
    # count of units, not a value, and that it is not comparable with the others.
    # Nothing in it claims BBB is worth more than AAA.
    events = [event(ROOT, HOP, 1.0, "AAA", 10, index=i) for i in range(3)]
    events.append(event(ROOT, HOP, 999_999.0, "BBB", 11))
    line = exit_hop_highlight(hop(1.0, "AAA"), events=events, target=ROOT)
    assert "received 2 assets from the traced wallet" in line
    assert "The biggest by unit count is 999,999 BBB" in line
    assert "not a value" in line
    assert "not comparable with the other 1" in line
    assert "worth" not in line.lower()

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
