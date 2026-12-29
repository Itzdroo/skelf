"""The exported case file has to describe what it read.

A capped block window is the normal case for anyone pasting a range from a case
note. The document used to print the range that was asked for and then assert a
fact about transfers that were never fetched, both of which a reader believes
long before they reach the Warnings section.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def source() -> str:
    return APP_JS.read_text()


def test_the_case_file_prints_the_range_it_read() -> None:
    """The header prints metadata.from_block/to_block, which the pipeline now
    fills from the ingestion result rather than from the request."""

    text = source()
    assert "<span>Blocks <b>${escapeHtml(String(metadata.from_block))} - ${escapeHtml(String(metadata.to_block))}</b></span>" in text


def test_a_cut_window_is_said_at_the_top_of_the_document() -> None:
    text = source()
    assert "requested_from_block" in text
    assert "Block window cut." in text
    assert "Nothing outside the read range was fetched." in text
    # The notice has to sit above the metrics, not down in Warnings.
    assert text.index("${cutNotice}") < text.index("<h2>Where the money went</h2>")


def test_no_exit_hop_is_not_claimed_when_nothing_was_read() -> None:
    text = source()
    assert "No transfers from this wallet appeared in the blocks read" in text
    # Both the case file and the live panel decide on the transfer count.
    assert text.count("transferCount === 0") >= 1
    assert "transfers === 0" in text
