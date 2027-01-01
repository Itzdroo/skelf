"""What counts as a movement, decided once, before anything reads the list."""

from __future__ import annotations

from app.models.schemas import DecodedTransferEvent
from app.services.admission import IMPOSSIBLE, NO_ADDRESS, ZERO, admit


def event(*, raw: int = 1_000, amount: float | None = None, sender: str = "0xaaa", recipient: str = "0xbbb") -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0xtoken",
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address=sender,
        to_address=recipient,
        value_raw=raw,
        amount=float(raw) / 1_000 if amount is None else amount,
        token_symbol="TKN",
        decimals=3,
        block_number=1,
        block_timestamp=1_000,
        tx_hash="0x" + "ab" * 32,
        log_index=0,
        depth=0,
    )


def test_an_impossible_amount_is_not_a_movement():
    result = admit([event(raw=2**256 - 1, amount=1e71), event(raw=5_000)])

    assert len(result.events) == 1
    assert result.excluded == {IMPOSSIBLE: 1}
    assert result.rows and result.rows[0]["reason"] == IMPOSSIBLE
    assert "impossible amount" in (result.summary() or "")


def test_a_transfer_of_zero_moved_nothing():
    result = admit([event(raw=0, amount=0.0), event(raw=7)])

    assert len(result.events) == 1
    assert result.excluded == {ZERO: 1}


def test_a_row_with_no_side_is_not_a_transfer():
    result = admit([event(sender="")])

    assert result.events == []
    assert result.excluded == {NO_ADDRESS: 1}


def test_every_exclusion_is_named_in_one_sentence():
    result = admit([event(raw=2**256 - 1, amount=1e71), event(raw=0, amount=0.0), event(raw=9)])

    sentence = result.summary() or ""
    assert "1 transfer(s) carrying an impossible amount" in sentence
    assert "1 transfer(s) of zero" in sentence
    assert "named here rather than dropped quietly" in sentence
    assert len(result.events) == 1


def test_nothing_excluded_says_nothing():
    result = admit([event()])

    assert result.summary() is None
    assert result.notes == []
