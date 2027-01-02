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


def test_the_lead_says_which_asset_its_number_is_counted_in() -> None:
    """No amount in this sentence is presented as a value, and none is called largest.

    "The largest amount that left for it" was chosen by raw number across assets,
    so a case whose drain was 53 ETH led with 1,498,360.96 PEPE. The sentence now
    names the asset the hop is in, counts the others without comparing them, and
    says which units each number is in.
    """

    source = (__import__("pathlib").Path(__file__).resolve().parents[1] / "app" / "services" / "pipeline.py").read_text()
    assert "counted in {symbol}'s own units" in source
    assert "The biggest by unit count is" in source
    assert "which is a count of " in source and "and not a value" in source
    assert "the largest amount that left for it" not in source
