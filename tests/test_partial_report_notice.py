"""A partial trace has to say so where the reader is, not in a field they never open.

A case the budget stopped is not reproducible and is not whole: the coverage
object says so, and the coverage object lives in a section a buyer may never
scroll to. The exported case file is the document that leaves the building, so
the sentence belongs on page one, in the report's own voice, with the numbers the
trace actually has.

The export must still be produced. A buyer who needs a partial report should get
one; it just has to be a partial report that says it is partial.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def _source() -> str:
    return APP_JS.read_text()


def test_the_export_notices_a_trace_the_budget_stopped() -> None:
    source = _source()

    assert "Partial trace." in source, "the exported case file no longer says it is partial"
    assert "coverage.stopped_early" in source, (
        "the notice no longer reads stopped_early, so a trace the budget cut exports as if it were whole"
    )
    assert 'coverage.blocks_not_read_reason || "") === "budget"' in source, (
        "a window cut by the budget is no longer recognised"
    )


def test_the_notice_sits_on_page_one_before_the_case_details() -> None:
    source = _source()

    notice = source.index("${partialNotice}")
    meta = source.index('<div class="meta">')
    assert notice < meta, (
        "the partial notice is printed below the case details, where a reader meets it after the figures"
    )


def test_the_notice_does_not_repeat_the_floor_sentence() -> None:
    source = _source()

    assert "floorSentence" in source
    assert "/floor/i.test(cutSentence" in source, (
        "the floor sentence is appended unconditionally, which repeats it when the coverage note already ends with it"
    )
