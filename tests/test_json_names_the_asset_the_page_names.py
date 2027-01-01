"""The JSON and the screen must name the same asset.

The documented case's token answers no symbol(), so the decoder gives it the
placeholder TKN-000000 while the contract calls itself Blur Pool. The page and
the caption said Blur Pool; the payload's links said TKN-000000, so an API
consumer and a reader disagreed about the same transfer.
"""

from __future__ import annotations

from pathlib import Path

from app.services.serializer import asset_label

PAGE_DIR = Path(__file__).resolve().parents[1] / "app" / "static"


def test_a_named_contract_replaces_the_placeholder() -> None:
    transfer = {"token_symbol": "TKN-000000", "token_name": "Blur Pool"}
    assert asset_label(transfer) == "Blur Pool"


def test_a_real_symbol_is_left_alone() -> None:
    transfer = {"token_symbol": "USDC", "token_name": "USD Coin"}
    assert asset_label(transfer) == "USDC"


def test_a_placeholder_with_no_name_stays_a_placeholder() -> None:
    assert asset_label({"token_symbol": "TKN-000000", "token_name": None}) == "TKN-000000"


def test_an_empty_symbol_falls_back_to_the_name() -> None:
    assert asset_label({"token_symbol": "", "token_name": "Blur Pool"}) == "Blur Pool"


def test_every_page_that_links_pricing_links_terms_and_privacy() -> None:
    """A product that takes money has no business hiding its terms behind a guess."""

    pages = sorted(PAGE_DIR.glob("*.html"))
    linked = [page for page in pages if "skelf.vercel.app/pricing" in page.read_text()]
    assert linked, "the pricing link moved; this test would pass by finding nothing"
    for page in linked:
        text = page.read_text()
        assert "skelf.vercel.app/terms" in text, page.name
        assert "skelf.vercel.app/privacy" in text, page.name


def test_the_export_uses_one_label_rule_everywhere() -> None:
    """The audit found the placeholder in four more paths than the links.

    Transaction subtitles, the conservation block, the trail, the value-read rows
    and the per-wallet feature rows all printed TKN-000000 while the links, the
    caption and the page said Blur Pool. They now all go through display_name.
    """

    from app.services.conservation import display_name

    assert display_name("TKN-000000", "Blur Pool") == "Blur Pool"
    assert display_name("TKN-000000", None) == "TKN-000000"
    assert display_name("USDC", "USD Coin") == "USDC"
    assert display_name("", "Blur Pool") == "Blur Pool"


def test_the_rule_is_the_only_one() -> None:
    """serializer.asset_label and conservation.display_name must not drift apart."""

    from app.services.conservation import display_name
    from app.services.serializer import asset_label

    cases = [
        {"token_symbol": "TKN-000000", "token_name": "Blur Pool"},
        {"token_symbol": "TKN-000000", "token_name": None},
        {"token_symbol": "USDC", "token_name": "USD Coin"},
        {"token_symbol": "", "token_name": "Blur Pool"},
    ]
    for transfer in cases:
        assert asset_label(transfer) == display_name(transfer["token_symbol"], transfer["token_name"])


def test_the_provisional_figure_says_where_it_came_from() -> None:
    """A number a buyer cannot trace is a number they have to take on trust.

    The sentence is a client-side constant, not a payload field, because the
    figure is an evaluation of the model rather than something the API measured
    for the case in front of the reader. It now says what it was measured on and
    when, and the same figures live in the model caveat.
    """

    from pathlib import Path

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text()
    caveat = (Path(__file__).resolve().parents[1] / "app" / "services" / "ml" / "caveat.py").read_text()

    for text in (app_js, caveat):
        assert "177" in text
        assert "7.3%" in text
    assert "30 December 2026" in app_js
    assert "not a figure this case produced" in app_js


def test_the_exported_file_carries_what_the_ranking_was_computed_from() -> None:
    """The case file is handed to someone else; it must let them check the order.

    buildExportPackage whitelisted eleven fields and dropped value_read and
    wallet_features, so the exported file carried the ranking and not its inputs.
    """

    from pathlib import Path

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text()
    start = app_js.index("function buildExportPackage")
    end = app_js.index("function buildReportHtml")
    body = app_js[start:end]
    assert "value_read: payload.value_read" in body
    assert "wallet_features: payload.wallet_features" in body
    assert "ml_risk: payload.ml_risk" in body
