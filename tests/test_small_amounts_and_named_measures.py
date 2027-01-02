"""A movement printed as 0.0000 reads as no movement, and a largest amount with
no measure reads as the size of the hop.

Both sentences are written by the server, so both are fixed there: a renderer
that reformatted numbers inside stored prose would make the document disagree
with the evidence it prints beside it.
"""

from __future__ import annotations

from app.services.reporting import _amount_text


def test_an_amount_too_small_for_four_decimals_still_shows_it_moved() -> None:
    assert _amount_text(0.00004) == "0.00004"
    # Above a ten-thousandth, four decimals already show it moved.
    assert _amount_text(0.000123456) == "0.0001"
    assert _amount_text(0.0) == "0.0000"


def test_ordinary_amounts_keep_four_decimals() -> None:
    assert _amount_text(7925454.1407) == "7,925,454.1407"
    assert _amount_text(0.27) == "0.2700"
    assert _amount_text(11251.0) == "11,251.0000"


def test_the_largest_amount_says_what_it_is_counted_in() -> None:
    source = (__import__("pathlib").Path(__file__).resolve().parents[1] / "app" / "services" / "pipeline.py").read_text()
    assert "the largest amount that left for it, counted in {symbol}'s own units" in source
    assert "the largest amount that left for it{tail}" not in source
