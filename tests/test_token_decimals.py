"""A decimals count nobody could read must not become a real number.

An earlier version of the token metadata read returned 18 on any failure. That
turned "we could not ask" into a value, and every amount for that token came out
wrong by 10^(d-18) - a trillion times off for a six-decimal stablecoin - with
nothing in the case file saying so. These tests cover the three paths the read
can take: it answers, it answers on the retry, and it never answers.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.models.schemas import DecodedTransferEvent
from app.services.ml.features import build_profiles
from app.services.pipeline import _assumed_decimals_warning
from app.services.web3_client import EthereumClient


class _Decimals:
    def __init__(self, outcome: list[Any]) -> None:
        self.outcome = outcome

    def call(self) -> int:
        result = self.outcome.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class _Functions:
    def __init__(self, outcome: list[Any]) -> None:
        self.outcome = outcome

    def decimals(self) -> _Decimals:
        return _Decimals(self.outcome)


class _Contract:
    def __init__(self, outcome: list[Any]) -> None:
        self._functions = _Functions(outcome)

    @property
    def functions(self) -> _Functions:
        return self._functions


class _Eth:
    def __init__(self, outcome: list[Any]) -> None:
        self.outcome = outcome

    def contract(self, **_kwargs: Any) -> _Contract:
        return _Contract(self.outcome)


class _W3:
    def __init__(self, outcome: list[Any]) -> None:
        self.eth = _Eth(outcome)


def _client(outcome: list[Any]) -> EthereumClient:
    client = EthereumClient.__new__(EthereumClient)
    # w3 is a property over the provider list, so the stub goes in where the
    # client keeps its providers rather than on the attribute.
    client._providers = [("stub", _W3(outcome))]
    client._active_provider = 0
    client._token_cache = {}
    client._rpc_call = lambda operation, action: operation()  # type: ignore[assignment]
    return client


def test_it_answers_and_nothing_is_assumed() -> None:
    client = _client([6])
    metadata = client.get_token_metadata("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48")

    assert metadata.decimals == 6
    assert metadata.decimals_assumed is False


def test_it_fails_once_then_answers_on_the_retry() -> None:
    client = _client([RuntimeError("rate limited"), 8])
    metadata = client.get_token_metadata("0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599")

    assert metadata.decimals == 8
    assert metadata.decimals_assumed is False


def test_it_never_answers_and_the_assumption_is_marked() -> None:
    client = _client([RuntimeError("refused"), RuntimeError("refused again")])
    metadata = client.get_token_metadata("0x1111111111111111111111111111111111111111")

    assert metadata.decimals == 18, "18 is the arithmetic default, not a reading"
    assert metadata.decimals_assumed is True


def test_an_out_of_range_answer_is_treated_as_no_answer() -> None:
    """A contract that answers nonsense has not told us its decimals."""

    client = _client([9999, 9999])
    metadata = client.get_token_metadata("0x2222222222222222222222222222222222222222")

    assert metadata.decimals_assumed is True


def test_the_warning_names_the_tokens() -> None:
    warning = _assumed_decimals_warning({"0xaaa": "USDC", "0xbbb": "WBTC"})

    assert warning is not None
    assert "USDC, WBTC" in warning
    assert "assume 18 decimals" in warning
    assert "left out of the risk model's value features" in warning
    assert _assumed_decimals_warning({}) is None


def _event(amount: float, assumed: bool, sender: str, recipient: str) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0x" + "1" * 40,
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address=sender,
        to_address=recipient,
        value_raw=int(amount),
        amount=amount,
        token_symbol="USDC",
        decimals=18 if assumed else 6,
        decimals_assumed=assumed,
        block_number=100,
        block_timestamp=1_700_000_000,
        tx_hash="0x" + "ab" * 32,
        log_index=1,
    )


def test_an_assumed_amount_is_kept_out_of_the_value_features() -> None:
    """value_retention is shown to a reader as a reason, so it cannot rest on a guess."""

    wallet = "0x" + "2" * 40
    other = "0x" + "3" * 40
    real = [_event(10.0, False, other, wallet), _event(4.0, False, wallet, other)]
    with_guess = real + [_event(1_000_000.0, True, other, wallet)]

    real_profile = build_profiles(real)[wallet.lower()]
    guessed_profile = build_profiles(with_guess)[wallet.lower()]

    assert guessed_profile.features["value_retention"] == pytest.approx(
        real_profile.features["value_retention"]
    )
    assert guessed_profile.features["out_in_ratio"] == pytest.approx(
        real_profile.features["out_in_ratio"]
    )
