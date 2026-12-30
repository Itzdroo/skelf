"""The paragraph a complainant reads: each case writes its own sentence."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.plain_summary import (
    STOPPED_AT_CONTRACT,
    STOPPED_AT_EXCHANGE,
    STOPPED_AT_WALLET,
    NOT_FOLLOWED,
    build_plain_summary,
    where_it_stopped,
)


def hop(amount=10.0, symbol="USDT", entity=None):
    return SimpleNamespace(amount=amount, token_symbol=symbol, entity=entity)


def trail(hops=()):
    return SimpleNamespace(hops=list(hops))


def step(sender, recipient):
    return SimpleNamespace(from_address=sender, to_address=recipient)


def test_money_that_reached_an_exchange_says_whose_records_hold_it() -> None:
    entity = SimpleNamespace(name="Binance", label="Binance 14")
    text = build_plain_summary(exit_hop=hop(entity=entity), trail=trail(), has_events=True)
    assert "Binance 14" in text
    assert "exchange" in text
    assert "only the exchange can say" in text


def test_a_contract_the_case_called_is_a_step_not_a_destination() -> None:
    exit_hop = hop()
    exit_hop.address = "0xcontract"
    situation = where_it_stopped(
        exit_hop=exit_hop, trail=trail([step("root", "0xcontract")]), has_events=True,
        protocol_addresses=frozenset({"0xcontract"}),
    )
    assert situation == STOPPED_AT_CONTRACT
    text = build_plain_summary(
        exit_hop=exit_hop,
        trail=trail([step("root", "0xcontract")]),
        has_events=True,
        protocol_addresses=frozenset({"0xcontract"}),
    )
    assert "a contract is not a place money sits" in text.lower()


def test_no_exit_hop_says_the_trace_could_not_follow_it_out() -> None:
    text = build_plain_summary(exit_hop=None, trail=trail(), has_events=True)
    assert "could not follow" in text
    assert "not a statement that the trail ends there" in text


def test_a_window_with_no_transfers_does_not_say_nothing_happened() -> None:
    text = build_plain_summary(exit_hop=None, trail=trail(), has_events=False)
    assert "does not mean nothing happened" in text


def test_value_that_left_and_was_not_followed_says_so_rather_than_implying_a_trail() -> None:
    text = build_plain_summary(exit_hop=hop(), trail=trail(), has_events=True)
    assert "could not follow it past" in text


def test_a_wallet_to_wallet_trail_counts_the_wallets_it_passed_through() -> None:
    text = build_plain_summary(
        exit_hop=hop(symbol="USDT"),
        trail=trail([step("root", "a"), step("a", "b")]),
        has_events=True,
        token_symbol="USDT",
    )
    assert "2 wallets" in text
    assert "USDT" in text


def test_there_is_no_fixed_closing_line() -> None:
    """Two different cases must not end with the same sentence."""

    exchange = build_plain_summary(
        exit_hop=hop(entity=SimpleNamespace(name="OKX", label="")), trail=trail(), has_events=True
    )
    wallet = build_plain_summary(
        exit_hop=hop(), trail=trail([step("root", "a")]), has_events=True, token_symbol="USDT"
    )
    assert exchange.split(".")[-2].strip() != wallet.split(".")[-2].strip()
