from __future__ import annotations

from app.services.pipeline import _decode_priority

ROOT = "0x" + "1" * 40
OTHER = "0x" + "2" * 40


def topic(address: str) -> str:
    return "0x" + "0" * 24 + address.removeprefix("0x")


def log(sender: str, recipient: str, value: int) -> dict:
    return {"topics": ["0xddf2", topic(sender), topic(recipient)], "data": "0x" + format(value, "064x")}


def test_the_roots_own_transfers_are_decoded_before_a_larger_stranger() -> None:
    # The exit hop is chosen from the root's transfers, so a budget cut must never
    # drop one of them to decode a bigger transfer somewhere else: that is how the
    # same case named a GNO hop in one run and an ETH hop in the next.
    roots_small = log(ROOT, OTHER, 4)
    strangers_large = log(OTHER, "0x" + "3" * 40, 10**24)
    ordered = sorted([strangers_large, roots_small], key=lambda row: _decode_priority(row, ROOT))
    assert ordered[0] is roots_small


def test_everything_else_is_decoded_largest_first() -> None:
    big = log(OTHER, "0x" + "3" * 40, 10**20)
    small = log(OTHER, "0x" + "4" * 40, 5)
    ordered = sorted([small, big], key=lambda row: _decode_priority(row, ROOT))
    assert ordered[0] is big


def test_a_transfer_between_the_root_and_nobody_is_still_the_roots() -> None:
    # The root can be either end, and both are the root's own transfers.
    inbound = log(OTHER, ROOT, 1)
    stranger = log(OTHER, "0x" + "5" * 40, 10**18)
    ordered = sorted([stranger, inbound], key=lambda row: _decode_priority(row, ROOT))
    assert ordered[0] is inbound
