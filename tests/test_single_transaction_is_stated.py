"""A window that holds one transaction is the demo's strongest fact.

All 78 links in the documented case came out of one Blur transaction: 45 Transfer
events plus 15 order events in a single receipt. A buyer sees one hash on every
edge and reads it as fabricated data unless the page says what it is. Said plainly
it is a claim about how much the tool reads from one event, not an apology.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def test_the_banner_states_a_single_transaction_and_counts_honestly():
    source = APP_JS.read_text()
    assert "function singleTransaction(payload)" in source
    body = source.split("function singleTransaction(", 1)[1].split("\n}", 1)[0]
    assert "decoded_event_count" in body
    assert "Every link here comes from one transaction" in source
    # The transfer count comes from the decoded events, not from the link count.
    banner = source.split("const singleText = single", 1)[1].split(": \"\";", 1)[0]
    assert "single.transfers" in banner


def test_the_tooltip_says_when_it_is_the_only_transaction():
    body = APP_JS.read_text().split("function linkTooltip(", 1)[1].split("\n}", 1)[0]
    assert "all in this one transaction" in body
    assert "singleTransaction(state.payload)" in body
