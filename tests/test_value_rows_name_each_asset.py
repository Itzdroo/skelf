"""A row says what the wallet actually received, asset by asset.

The rows printed one total with one unit beside it. When that unit became the
token's name, "9.0000 Blur Pool received" described a count of BSIDE transfers as
an amount of a different token, two paragraphs above a sentence calling BSIDE one
unit of a non-fungible asset. A non-fungible row is counted in units, never dressed
as an amount, and a mixed wallet carries one clause per asset.
"""

from __future__ import annotations

from app.models.schemas import DecodedTransferEvent
from app.services.reporting import _wallet_movement

WALLET = "0x" + "aa" * 20
OTHER = "0x" + "bb" * 20


def event(symbol: str, standard: str, amount: float, *, to: str = WALLET, name: str | None = None) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0x" + "11" * 20,
        event_type="erc20_transfer",
        asset_standard=standard,
        from_address=OTHER,
        to_address=to,
        value_raw=1,
        amount=amount,
        token_symbol=symbol,
        decimals=18,
        block_number=1,
        block_timestamp=1,
        tx_hash="0x" + "44" * 32,
        log_index=0,
        token_name=name,
    )


def test_a_non_fungible_row_is_counted_in_units_not_as_an_amount():
    movement = _wallet_movement([event("BSIDE", "ERC721", 1.0), event("BSIDE", "ERC721", 1.0)], WALLET)
    assert movement.startswith("2 BSIDE (ERC-721 units) received")
    assert "2.0000" not in movement


def test_a_mixed_wallet_carries_one_clause_per_asset():
    movement = _wallet_movement(
        [event("BSIDE", "ERC721", 1.0), event("TKN-000000", "ERC20", 0.0367, name="Blur Pool")],
        WALLET,
    )
    assert "1 BSIDE (ERC-721 units) and 0.0367 Blur Pool received" in movement
    assert "TKN-000000" not in movement


def test_what_it_sent_is_named_separately():
    sent = DecodedTransferEvent(**{**event("BSIDE", "ERC721", 1.0).model_dump(), "from_address": WALLET, "to_address": OTHER})
    movement = _wallet_movement([event("BSIDE", "ERC721", 1.0), sent], WALLET)
    assert "sent on" in movement
    assert "1 BSIDE (ERC-721 units) sent on" in movement


def test_a_wallet_that_sent_nothing_says_so():
    assert _wallet_movement([event("BSIDE", "ERC721", 1.0)], WALLET).endswith("nothing sent on")
