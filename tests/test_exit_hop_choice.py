"""Which asset the exit hop card names, when several left at once.

The hop's identity is the first block in which value left for a wallet that is
not infrastructure, and chain order decides that so the same input gives the
same answer. Which asset that hop is remembered by is a separate decision, and
chain order is the wrong one: on the Relay case the first row by log index was
0.00501 AAVE while 53.44571529086 ETH and 84,075.200391 USDC left the same
wallet in the same block. The card headlined the dust.
"""

from __future__ import annotations

from app.models.schemas import DecodedTransferEvent
from app.services.exit_hop import resolve_exit_hop

ROOT = "0x4cd00e387622c35bddb9b4c962c136462338bc31"
HOP = "0xF12f96d0F31614b8Da5853D8Ab8Bf80B2B8d6436"
BLOCK = 26756069


def event(
    *,
    symbol: str,
    amount: float,
    log_index: int,
    standard: str = "ERC20",
    to_address: str = HOP,
    block: int = BLOCK,
    contract: str = "0x7Fc66500c84A76Ad7e9c93437bFc5Ac33E2DdAe5",
    sender: str = ROOT,
) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address=contract,
        event_type="native_transfer" if standard == "NATIVE" else "erc20_transfer",
        asset_standard=standard,
        from_address=sender,
        to_address=to_address,
        value_raw=int(amount * 1e6),
        amount=amount,
        token_symbol=symbol,
        decimals=6,
        block_number=block,
        block_timestamp=1_700_000_000,
        tx_hash="0xdad08b092f46e8c2552f28e039b6ef88c0b8b86c39c830e634c8f85a27331944",
        log_index=log_index,
    )


def test_the_chain_coin_beats_a_dust_token_that_sorted_first() -> None:
    """The Relay shape: AAVE at log 0, ETH and USDC later in the same block."""

    events = [
        event(symbol="AAVE", amount=0.005010384414863943, log_index=0),
        event(symbol="ETH", amount=53.44571529086, log_index=1076, standard="NATIVE",
              contract="0x0000000000000000000000000000000000000000"),
        event(symbol="USDC", amount=84075.200391, log_index=1088),
    ]
    hop = resolve_exit_hop(events, target=ROOT)
    assert hop is not None
    assert hop.token_symbol == "ETH"
    assert hop.amount == 53.44571529086
    assert hop.block_number == BLOCK
    assert hop.address == HOP
    assert hop.assets_in_hop == 3


def test_a_stablecoin_beats_a_larger_dust_token() -> None:
    """PEPE units are not value. 1.5m PEPE is less than 84,075 USDC."""

    events = [
        event(symbol="PEPE", amount=1_498_360.962086912, log_index=1076),
        event(symbol="USDC", amount=84075.200391, log_index=1088),
        event(symbol="APU", amount=2028.500689774481, log_index=1058),
    ]
    hop = resolve_exit_hop(events, target=ROOT)
    assert hop is not None
    assert hop.token_symbol == "USDC"


def test_a_gas_level_native_row_does_not_take_the_headline() -> None:
    """One whole coin is the floor: below it the native row reads as gas."""

    events = [
        event(symbol="ETH", amount=0.001, log_index=0, standard="NATIVE",
              contract="0x0000000000000000000000000000000000000000"),
        event(symbol="USDC", amount=250_000.0, log_index=4),
    ]
    hop = resolve_exit_hop(events, target=ROOT)
    assert hop is not None
    assert hop.token_symbol == "USDC"


def test_the_documented_case_is_unchanged() -> None:
    """Twelve BSIDE transfers, one asset: nothing to choose between them."""

    root = "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea"
    hop_address = "0x02EfC390c8c60e978e991B15D71EBAA34783f090"
    events = [
        event(
            symbol="BSIDE",
            amount=1.0,
            log_index=274 + index,
            standard="ERC721",
            to_address=hop_address,
            block=16905894,
            contract="0x3fF1b1bB4C4B4C5E5b2C6C2b0d4A5D6e7F8a9B0c",
            sender=root,
        )
        for index in range(12)
    ]
    hop = resolve_exit_hop(events, target=root)
    assert hop is not None
    assert hop.token_symbol == "BSIDE"
    assert hop.block_number == 16905894
    assert hop.assets_in_hop == 1


def test_the_same_input_gives_the_same_hop_twice() -> None:
    events = [
        event(symbol="AAVE", amount=0.005, log_index=3),
        event(symbol="USDC", amount=84075.2, log_index=9),
        event(symbol="USDC", amount=84075.2, log_index=9, to_address=HOP),
    ]
    first = resolve_exit_hop(events, target=ROOT)
    second = resolve_exit_hop(list(reversed(events)), target=ROOT)
    assert first is not None and second is not None
    assert (first.token_symbol, first.tx_hash, first.block_number) == (
        second.token_symbol,
        second.tx_hash,
        second.block_number,
    )
