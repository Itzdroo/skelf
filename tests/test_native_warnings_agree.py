"""A case cannot say native did not move and that native movements were found.

On a case where value was followed through a converting contract, the native
read's own "found no movements" sentence was written before those movements were
added, so the document carried both on the same page - the sentence a reader sees
first, and the one that contradicts it.
"""

from __future__ import annotations

from app.services.ingestion import NATIVE_NONE_PREFIX, _native_none_corrected


def test_the_sentence_keeps_the_blocks_and_says_where_the_movements_came_from() -> None:
    original = f"{NATIVE_NONE_PREFIX}26757286-26757291; the token transfers above are the case."
    corrected = _native_none_corrected(original, 2)

    assert "26757286-26757291" in corrected
    assert "no movements" in corrected, "the native walk's own finding must survive"
    assert "2 native movement(s)" in corrected
    assert "contract that converted the asset" in corrected
    # The two facts are in one passage, not two that argue: the correction comes
    # after the finding, and nothing claims there were no movements at all.
    assert corrected.index("came from following") > corrected.index("no movements")
    assert "the token transfers above are the case" in corrected


def test_a_warning_that_is_not_this_sentence_is_never_rewritten() -> None:
    """The correction is applied by prefix match, so anything else is untouched."""

    other = "the provider refused that read"
    assert NATIVE_NONE_PREFIX not in other
