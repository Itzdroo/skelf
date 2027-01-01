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
