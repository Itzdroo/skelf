"""The exported case file has to describe what it read.

A capped block window is the normal case for anyone pasting a range from a case
note. The document used to print the range that was asked for and then assert a
fact about transfers that were never fetched, both of which a reader believes
long before they reach the Warnings section.
"""

from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
APP_JS = STATIC / "app.js"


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


def test_an_empty_case_does_not_claim_what_it_never_read() -> None:
    """A zero-transfer case must not print a null block, nor say the wallets
    reconciled, nor repeat the no-transfers sentence three times.

    The first version of this fix was rendered against a payload that still had
    transfers in it, and the page contradicted itself twice on one page. These
    assertions exist because the page, not the line, is what a reader sees.
    """

    text = source()
    # A null block prints as an em dash, not the word null.
    assert "const metricValue = (value) =>" in text
    assert "\\u2014" in text
    # The reconciliation claim needs transfers behind it.
    assert "if (!needing && !unexplained.length && transfersRead > 0) {" in text
    assert "} else if (seen && transfersRead > 0) {" in text
    # The model note and the ranking placeholder must not both repeat it.
    assert "!(transferCount === 0)" in text
    assert "No ranking: no transfers were read in this window." in text


def test_the_empty_ranking_says_why_it_is_empty() -> None:
    """A chain that ranks nothing and a window with nothing to rank are two
    different facts, and the footer used to state the first for both."""

    text = source()
    assert "No wallet is scored because no transfer was read in this window" in text
    assert "No wallet is scored on this chain" in text


def test_the_trail_says_it_was_not_tested_when_nothing_was_read() -> None:
    """"The token carrying most of this case" implies there is one. On an empty
    window there is no token to name and no trail to test."""

    # The sentence moved into app/static/copy.js when the copy builders were made
    # testable; tests/test_report_sentences.py now asserts what it says against a
    # fixture payload rather than that the string exists in a file.
    copy = (STATIC / "copy.js").read_text()
    assert "it was not tested here" in copy
    assert "no transfer was read in this" in copy
    assert "The trail follows one token at a time. It followed ${followed}" in copy
