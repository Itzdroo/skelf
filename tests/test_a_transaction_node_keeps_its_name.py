"""One transaction node, one name, whichever provider answered.

The internal-transfer row index used to come from the provider's traceId when it
was present and from a hash of the movement when it was not, so the same case
drew 95 nodes on one machine and 96 on another. A reader clicks a transaction
node; its identity may not depend on the shape of an API response.
"""

from __future__ import annotations

from app.services.native_transfers import _row_index
from app.services.serializer import transaction_node_id

TX = "0xe5f97a904ff73b805630692cf409c3f0f1029840479f2f866761c067fe1d6fb5"
SENDER = "0x206e3aa2bb8b340401ff3dd9d030b3727225ca37"
RECIPIENT = "0xb929c7215c0ec8ebad5fbf73b1da63bccfff1896"
VALUE = 37_750_098_754_125_521_179


def test_a_trace_id_does_not_change_the_index() -> None:
    with_trace = {"traceId": "0_1", "index": "1"}
    without = {}
    assert _row_index(with_trace, kind="internal", sender=SENDER, recipient=RECIPIENT, value=VALUE, tx_hash=TX) == (
        _row_index(without, kind="internal", sender=SENDER, recipient=RECIPIENT, value=VALUE, tx_hash=TX)
    )


def test_two_movements_in_one_transaction_keep_separate_names() -> None:
    first = _row_index({}, kind="internal", sender=SENDER, recipient=RECIPIENT, value=VALUE, tx_hash=TX)
    second = _row_index({}, kind="internal", sender=SENDER, recipient=RECIPIENT, value=VALUE + 1, tx_hash=TX)
    assert first != second
    assert transaction_node_id(TX, first) != transaction_node_id(TX, second)


def test_the_same_case_draws_the_same_node_count_twice() -> None:
    """The count a page prints must not move between two runs of one case."""

    def count() -> int:
        rows = [
            {"traceId": "0_1", "index": "1"},
            {"index": "2"},
            {},
        ]
        ids = {
            transaction_node_id(TX, _row_index(row, kind="internal", sender=SENDER, recipient=RECIPIENT,
                                               value=VALUE + position, tx_hash=TX))
            for position, row in enumerate(rows)
        }
        return len(ids)

    assert count() == count() == 3
