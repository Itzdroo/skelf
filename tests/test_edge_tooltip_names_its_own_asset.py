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
    source = APP_JS.read_text()
    body = source.split("function linkTooltip(", 1)[1].split("\n}", 1)[0]
    assert "assetText(edge.token, edge.asset_standard" in body
    assert "`Tx: ${hash}`" in body
    # The naming rule lives in one place, shared with the Sankey bands.
    shared = source.split("function assetText(", 1)[1].split("\n}", 1)[0]
    assert "ERC721" in shared and "TRC721" in shared
    assert "(ERC-721 units)" in shared
    # The case-wide unit is the fallback for an unresolved symbol, never the name.
    assert "looksPlaceholderToken(symbol) ? symbol :" in shared
