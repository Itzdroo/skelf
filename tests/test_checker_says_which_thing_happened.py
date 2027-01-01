"""A token with no ticker is not a broken token, and a failed read is not a finding.

The checker printed "Symbol could not be read" for both. Run on Blur Pool - a
contract that answers name() and has no symbol() - it read as a failure, while
the trace on the same contract said "the contract names Blur Pool and gives no
symbol", which is true and calm. The three headlines are now different sentences
because they are three different facts.
"""

from __future__ import annotations

from app.services.token_identity import TokenFacts, assess


def _facts(**kwargs) -> TokenFacts:
    base = dict(chain="ethereum", address="0x0000000000A39bb272e79075ade125fd351887Ac")
    base.update(kwargs)
    return TokenFacts(**base)


def test_a_contract_with_no_symbol_says_there_is_none() -> None:
    verdict = assess(_facts(symbol=None, symbol_status="none", name="Blur Pool"))
    assert verdict.headline == "No symbol reported"
    assert "legal" in verdict.reason
    assert "not a failure" in verdict.reason


def test_a_read_that_failed_says_the_read_failed() -> None:
    verdict = assess(_facts(symbol=None, symbol_status="unavailable"))
    assert verdict.headline == "Symbol could not be retrieved"
    assert "provider" in verdict.reason
    assert "not about the contract" in verdict.reason


def test_a_contract_with_a_symbol_still_reads_as_itself() -> None:
    verdict = assess(_facts(symbol="BLUR", symbol_status="reported", name="Blur Pool"))
    assert "Symbol" not in verdict.headline
    assert verdict.headline != "No symbol reported"
    assert verdict.headline != "Symbol could not be retrieved"


def test_the_three_headlines_are_three_sentences() -> None:
    none = assess(_facts(symbol=None, symbol_status="none", name="Blur Pool")).headline
    failed = assess(_facts(symbol=None, symbol_status="unavailable")).headline
    present = assess(_facts(symbol="BLUR", symbol_status="reported")).headline
    assert len({none, failed, present}) == 3, (none, failed, present)
