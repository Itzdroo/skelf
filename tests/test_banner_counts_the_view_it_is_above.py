"""The single-transaction line has to be true of the canvas it sits above.

The case has 45 decoded transfers, drawn as 78 links because each one passes
through the transaction node. Node Link draws 9 of those links between 7 wallets;
Sankey draws 4 bands between 4 wallets. A banner that quotes the case's link count
as though it were the picture is the same class of defect as a label that names the
wrong token: specific, and more wrong than the vague sentence it replaced.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def test_each_view_records_what_it_draws():
    source = APP_JS.read_text()
    node = source.split("function renderNodeLink(", 1)[1].split("\n}", 1)[0]
    assert "state.drawnView = {" in node and "links:" in node
    sankey = source.split("function renderSankey(", 1)[1].split("\n}", 1)[0]
    assert 'mode: "sankey"' in sankey


def test_the_banner_quotes_the_view_not_the_case():
    source = APP_JS.read_text()
    banner = source.split("const bandWord =", 1)[1].split("const singleText", 1)[0]
    assert 'drawn.mode === "sankey" ? "bands" : "links"' in banner
    assert "drawn.wallets" in banner and "drawn.links" in banner


def test_the_sankey_names_its_bands_the_same_way():
    source = APP_JS.read_text()
    sankey = source.split("function renderSankey(", 1)[1].split("function ", 1)[0]
    assert "assetText(item.token, item.asset_standard" in sankey
    assert 'linkLabels.append("title")' in sankey
