"""What a buyer reads when the provider refuses a window.

The sentence has to say what happened, whose limit it was, and the one thing that
fixes it - and it must not read as though the address or the case is wrong. The
old one said "try a narrower From/To block window", which named no window and,
when the app had chosen that window itself, asked the reader to narrow something
they never set.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.api.routes import log_range_refusal_message


def message(requested: str = 26757685) -> str:
    return log_range_refusal_message(
        {"from_block": 26757286, "to_block": 26757685},
        SimpleNamespace(to_block=requested),
    )


def test_it_names_the_blocks_it_tried() -> None:
    assert "blocks 26757286 to 26757685" in message()


def test_it_says_whose_limit_it_was_and_that_the_case_is_not_wrong() -> None:
    text = message()
    assert "provider" in text
    assert "limits how many blocks one request may cover" in text
    assert "Nothing about the address or the case is wrong" in text
    assert "Narrow the From and To blocks" in text


def test_it_says_when_the_app_chose_the_window() -> None:
    text = message(requested="latest")
    assert "The window was not yours to choose" in text
    assert "asked for the latest block" in text


def test_it_does_not_say_that_when_the_reader_chose_the_window() -> None:
    assert "not yours to choose" not in message(requested=26757685)


def test_it_invents_no_cap_number() -> None:
    # A threshold nobody confirmed is a figure a reader repeats.
    assert "400" not in message()
    assert "blocks per request" not in message()
