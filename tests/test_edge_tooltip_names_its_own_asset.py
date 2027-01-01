"""An edge tooltip names the asset that edge carried.

The tooltip was given the case's unit for every edge, so an edge whose band read
"9 BSIDE" was titled with the fungible token the case is about. Same mistake the
value rows stopped making: a tooltip names its own token, and a non-fungible edge
is counted in units.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def test_the_tooltip_uses_the_edges_own_token_and_units():
    body = APP_JS.read_text().split("function linkTooltip(", 1)[1].split("\n}", 1)[0]
    assert "edge.asset_standard" in body
    assert "ERC721" in body and "TRC721" in body
    assert "(ERC-721 units)" in body
    # The case-wide unit is the fallback for an unresolved symbol, never the name.
    assert "looksPlaceholderToken(symbol) ? symbol :" in body
    assert "`Tx: ${hash}`" in body
