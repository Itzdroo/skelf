"""The unit line names the contract, and attributes the name to it.

The canvas prints amounts with no suffix, so one line under it says what they are
denominated in. On the documented case the token answers no symbol, so the line
names the contract by address and says what the contract calls itself, without
turning the contract's own claim into Skelf's.
"""

from __future__ import annotations

from pathlib import Path

from app.models.schemas import DecodedTransferEvent
from app.services.reporting import amount_unit_line, native_unit

CONTRACT = "0x0000000000A39bb272e79075ade125fd351887Ac"


def event(symbol: str, standard: str, name: str | None = None) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address=CONTRACT,
        event_type="erc20_transfer",
        asset_standard=standard,
        from_address="0x" + "22" * 20,
        to_address="0x" + "33" * 20,
        value_raw=1,
        amount=1.0,
        token_symbol=symbol,
        decimals=18,
        block_number=1,
        block_timestamp=1,
        tx_hash="0x" + "44" * 32,
        log_index=0,
        token_name=name,
    )


def test_the_line_is_the_agreed_sentence():
    name, line = amount_unit_line([event("TKN-000000", "ERC20", "Blur Pool")])
    assert name == "Blur Pool"
    assert line == (
        "Amounts are in the token at 0x000000\u20261887Ac, which the contract names Blur Pool and gives no symbol."
    )


def test_a_resolved_symbol_is_named_by_its_symbol():
    name, line = amount_unit_line([event("USDC", "ERC20")])
    assert name == "USDC"
    assert line == "Amounts are in USDC (0x000000\u20261887Ac)."


def test_a_contract_that_answers_nothing_is_described_by_its_address():
    name, line = amount_unit_line([event("TKN-000000", "ERC20")])
    assert name is None
    assert "gives neither a symbol nor a name" in line


def test_the_value_rows_print_the_name():
    assert native_unit([event("TKN-000000", "ERC20", "Blur Pool")]) == "Blur Pool"


def test_the_page_uses_the_served_line():
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text()
    body = js.split("function renderChartUnit(", 1)[1].split("\n}", 1)[0]
    assert "metadata?.amount_unit_line" in body
    name_body = js.split("function amountUnitName(", 1)[1].split("\n}", 1)[0]
    assert "metadata?.amount_unit_name" in name_body
