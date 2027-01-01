"""Two builds meet the ranking package: one that has it, one that does not.

The deployed service must refuse to start without it. A clone of the public
repository must start, trace, draw the graph, find the exit hop and write the
report, and say on the page that no wallet is scored. Both are the same code
path, and the difference is one environment variable.
"""

from __future__ import annotations

import pytest

from app.models.schemas import ExitHop
from app.services import model_gate
from app.services.model_gate import (
    MODEL_NOT_INSTALLED_POINTER,
    NOT_INSTALLED_NOTE,
    require_model,
    unranked_assessment,
)
from app.services.reporting import NO_RANKING_ON_CHAIN_POINTER


def test_a_deployment_that_demands_a_model_refuses_to_start_without_one() -> None:
    with pytest.raises(RuntimeError) as refused:
        require_model(required=True, installed=False)
    message = str(refused.value)
    assert "SKELF_REQUIRE_MODEL" in message
    assert "skelf_ml" in message


def test_a_deployment_with_the_model_starts() -> None:
    require_model(required=True, installed=True)


def test_a_clone_is_allowed_to_run_without_one() -> None:
    require_model(required=False, installed=False)
    require_model(required=None, installed=False)


def test_a_build_with_no_model_ranks_no_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_gate, "MODEL_INSTALLED", False)
    assert model_gate.ranking_supported("ethereum") is False
    assert model_gate.ranking_supported("tron") is False


def test_the_unranked_assessment_carries_the_hop_and_no_scores() -> None:
    hop = ExitHop(
        address="0x0000000000000000000000000000000000000001",
        tx_hash="0xabc",
        block_number=1,
        amount=1.5,
        token_symbol="USDT",
    )
    assessment = unranked_assessment("ethereum", exit_hop=hop)

    assert assessment.ranking_installed is False
    assert assessment.ranking == []
    assert assessment.structural_order == []
    assert assessment.exit_hop is hop
    assert assessment.note == NOT_INSTALLED_NOTE
    # The model's own fields say what this build is, rather than borrowing a
    # version number it does not have.
    assert assessment.model_name == "not installed"
    assert assessment.model_version == "none"


def test_the_unranked_note_is_not_the_on_chain_one() -> None:
    """A missing install and a chain the model does not rank are two claims."""

    assert NOT_INSTALLED_NOTE != NO_RANKING_ON_CHAIN_POINTER
    assert "not installed" in NOT_INSTALLED_NOTE
    assert "not installed" in MODEL_NOT_INSTALLED_POINTER


def test_the_note_says_what_is_missing_and_what_is_not() -> None:
    lowered = NOT_INSTALLED_NOTE.lower()
    assert "no wallet is scored" in lowered
    assert "trace" in lowered and "exit hop" in lowered and "report" in lowered


def test_a_pipeline_with_no_model_constructs_no_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings
    from app.services import pipeline

    monkeypatch.setattr(pipeline, "MODEL_INSTALLED", False)
    analyzer = pipeline.FlowAnalyzer(Settings())
    assert analyzer.ml_risk is None
