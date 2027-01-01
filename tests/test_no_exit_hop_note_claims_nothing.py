"""A note may not promise a ranking the run did not produce.

On rekt:apecoin-rekt the thief was in the graph, every transfer out of the root
landed on an exchange, a token contract or a known protocol, and no wallet was
scored. The note said "the ranking covers the whole case instead" over an empty
table.
"""

import pytest

pytest.importorskip("skelf_ml", reason="the private ranking package is not installed")
from skelf_ml.engine import MODEL_PATH, _note
from pathlib import Path

from skelf_ml.model import RiskModel

ARTIFACT = MODEL_PATH


def test_no_exit_hop_and_no_ranking_says_so():
    model = RiskModel.load(ARTIFACT)
    text = _note(None, 0, model, 0, transfers_used=7)
    assert "no wallet is scored on this case" in text.lower()
    assert "covers the whole case" not in text


def test_no_exit_hop_with_a_ranking_still_says_it_covers_the_case():
    model = RiskModel.load(ARTIFACT)
    text = _note(None, 4, model, 0, transfers_used=7)
    assert "covers the whole case" in text
