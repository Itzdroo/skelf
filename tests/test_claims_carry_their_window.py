"""A total in a case file carries the window it was counted over, in its own sentence.

The property: skipping the qualifier means skipping the number. A reader who
copies "7 unique recipient addresses observed" into a charge sheet has copied a
claim about the whole chain; the sentence has to make that impossible by naming
the blocks the count came from, and it has to take those numbers from the same
coverage object the coverage block prints, so the two cannot disagree.
"""

from __future__ import annotations

import re

from app.models.schemas import DecodedTransferEvent, TraceCoverage
from app.services.graph_builder import GraphConstructionFactory
from app.services.reporting import UseCaseReportBuilder, window_qualifier

TOKEN = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
ROOT = "0x1111111111111111111111111111111111111111"
WINDOW = re.compile(r"in the (\d+)(?: of (\d+))? blocks? read ?(?:\((\d+)-(\d+)\))?")


def _event(recipient: str, block: int, index: int) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address=TOKEN,
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address=ROOT,
        to_address=recipient,
        value_raw=1_000_000,
        amount=1.0,
        token_symbol="USDT",
        decimals=6,
        block_number=block,
        block_timestamp=1_700_000_000 + block * 12,
        tx_hash=f"0x{block:064x}{index}",
        log_index=index,
    )


def _report(coverage, blocks=(100, 101, 102, 103, 104, 105)):
    events = [_event(f"0x{index:040x}", block, index) for index, block in enumerate(blocks, start=1)]
    graph = GraphConstructionFactory().build(events, max_depth=6)
    return UseCaseReportBuilder().build(
        graph, events, [], profile="incident_response", root_target=ROOT, coverage=coverage
    )


def test_the_recipient_total_names_the_blocks_it_was_counted_over():
    coverage = TraceCoverage(blocks_requested=6, blocks_read_for_tokens=6)
    report = _report(coverage)
    line = next(h for h in report.highlights if "unique recipient addresses" in h)
    match = WINDOW.search(line)
    assert match, f"a recipient total with no window in its sentence: {line!r}"
    assert (int(match.group(3)), int(match.group(4))) == (100, 105)


def test_a_partly_read_window_says_both_numbers_not_the_smaller_one():
    coverage = TraceCoverage(
        blocks_requested=10, blocks_read_for_tokens=6, blocks_not_read=4, blocks_not_read_reason="cap"
    )
    report = _report(coverage)
    line = next(h for h in report.highlights if "unique recipient addresses" in h)
    match = WINDOW.search(line)
    assert match, line
    assert match.group(1) == "6" and match.group(2) == "10", line


def test_the_sentence_and_the_coverage_block_read_from_one_object():
    """Changing the coverage object changes the sentence, so they cannot drift."""

    for read in (3, 6):
        coverage = TraceCoverage(blocks_requested=6, blocks_read_for_tokens=read)
        report = _report(coverage)
        line = next(h for h in report.highlights if "unique recipient addresses" in h)
        match = WINDOW.search(line)
        assert match and match.group(1) == str(read), (read, line)
        # When the whole window was read the sentence says the count once, and
        # when part of it was not it says both numbers; never the smaller alone.
        # A partial read names the requested window too; a whole one does not.
        assert match.group(2) == (None if read == 6 else "6"), line
        # Six events in six blocks: the locator is the same thing as the count.
        if read == 6:
            assert match.group(3) == "100" and match.group(4) == "105", line
        assert report.highlights  # the block itself is attached by the pipeline


def test_the_qualifier_never_claims_more_than_was_read():
    assert window_qualifier(None, []) == ""
    assert window_qualifier(TraceCoverage(), [7]) == "in the 1 block read (7-7)"
    # Four blocks read, two of them carrying events: the range is not the count,
    # so it is left to the coverage block rather than printed beside it.
    assert window_qualifier(TraceCoverage(blocks_requested=4, blocks_read_for_tokens=4), [7, 8]) == (
        "in the 4 blocks read"
    )
    # A read count that is not the span the events fell in prints no range: the
    # pairing would read as a contradiction, so the coverage block carries it.
    assert window_qualifier(TraceCoverage(blocks_requested=368, blocks_read_for_tokens=5), [7, 7]) == (
        "in the 5 of 368 blocks read"
    )
