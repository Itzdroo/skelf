"""The canvas amounts have no suffix, so the page has to say the unit somewhere.

The documented case moved a token whose symbol does not resolve, so every amount
on the canvas read as a bare number while the only token named near it was BSIDE,
an ERC-721 counted as one rather than as an amount. A reader pairs the two and
gets a fraction of an indivisible token.
"""

from __future__ import annotations

from pathlib import Path

from app.models.schemas import DecodedTransferEvent
from app.services.reporting import native_unit

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def event(symbol: str, standard: str) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0x" + "11" * 20,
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
    )


def test_one_fungible_token_is_named():
    unit = native_unit([event("TKN-000000", "ERC20"), event("BSIDE", "ERC721")])
    assert unit == "TKN-000000"


def test_two_fungible_tokens_keep_the_generic_word():
    assert native_unit([event("USDC", "ERC20"), event("USDT", "ERC20")]) == "tokens"


def test_only_non_fungible_units_keep_the_generic_word():
    assert native_unit([event("BSIDE", "ERC721")]) == "tokens"


def test_the_page_carries_the_caption_and_uses_one_name():
    html = (STATIC / "index.html").read_text()
    assert 'id="chart-unit"' in html
    js = (STATIC / "app.js").read_text()
    assert "function amountUnitName(payload)" in js
    assert "function renderChartUnit(payload)" in js
    assert "renderChartUnit(rawPayload);" in js
    # The trail sentence names the token instead of describing it.
    assert 'amountUnitName(payload).name || "the token carrying most of this case"' in js


def test_a_served_caption_shows_even_when_the_client_names_nothing():
    # The early return on an empty name hid the server's sentence on the one
    # shape where it is the only thing that can explain the amounts: a case whose
    # tokens all answer with no symbol, so the client resolves no name at all.
    js = (STATIC / "app.js").read_text()
    assert "if (!unit.name && !fromServer) {" in js
    assert "line.textContent = fromServer\n" in js
    # The server's sentence is read before the name is judged.
    assert js.index('payload?.metadata?.amount_unit_line') < js.index("if (!unit.name && !fromServer) {")


def test_the_transfer_count_says_which_history_it_counts():
    # The documented case has 45 decoded events and its top ranked row prints
    # 3,923 transfers, because the score was built on the wider fetched history.
    # A bare "Transfers" column reads as a count of the case.
    js = (STATIC / "app.js").read_text()
    assert "<th>Transfers scored</th>" in js
    assert "the history each score was built on, not the transfers in this" in js
