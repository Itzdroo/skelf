"""An edge amount has to name its asset, or say nothing rather than "token".

The documented case moved value through Blur Pool, whose symbol() reverts, so the
decoder emitted the placeholder TKN-000000. The canvas printed "0.24975 token":
the same word on every amount, naming nothing a reader can look up. The graph's
aggregated edge had also dropped the token contract, so the label could not fall
back to it even though the payload carries it.

These are source-level guards on the two things that made that happen: the edge
keeps the contract, and the amount label never prints a placeholder word.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def read_app_js() -> str:
    return APP_JS.read_text()


def test_aggregated_edge_keeps_the_token_contract():
    """A label cannot name the asset if the graph threw the address away."""

    source = read_app_js()
    edge_block = source.split("edges.set(key, {", 1)
    assert len(edge_block) == 2, "the aggregated edge object moved; update this guard with it"
    body = edge_block[1].split("});", 1)[0]
    assert "contract_address: link?.contract_address" in body
    assert "asset_standard: link?.asset_standard" in body


def test_amount_label_drops_a_placeholder_word():
    """Unresolved symbol plus a real contract prints the amount alone."""

    source = read_app_js()
    body = source.split("function tokenLabelPlain(", 1)[1].split("\n}", 1)[0]
    assert 'if (address) return "";' in body, (
        "an unresolved token should print the number alone; the contract stays on the hover card"
    )
    assert "return `contract ${" not in body


def test_amount_label_only_appends_a_real_suffix():
    source = read_app_js()
    body = source.split("function edgeAmountText(", 1)[1].split("\n}", 1)[0]
    assert "label ? " in body and "formatAmount(amount)" in body
