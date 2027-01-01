"""Every name the analysis path uses has to be bound in that module.

A NameError shipped to the live demo on the documented case: the pipeline called
point_away_from_an_indistinct_ranking and never imported it. The suite was green
because no test walked that branch, and the flagship case returned 500 for
twenty-two seconds while health reported ok.

This test is deliberately blunt: it imports the pipeline and asserts the names its
body references from the reporting module are actually there, and it runs the
branch itself with a tied ranking.
"""

from __future__ import annotations

import ast
from pathlib import Path

import app.services.pipeline as pipeline
from app.services import reporting

PIPELINE = Path(__file__).resolve().parents[1] / "app" / "services" / "pipeline.py"


def test_the_pipeline_imports_every_reporting_helper_it_calls() -> None:
    tree = ast.parse(PIPELINE.read_text())
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id.startswith("point_away_from_")
    }
    assert called, "the pipeline no longer calls a pointer helper; check this test still applies"
    for name in called:
        assert hasattr(pipeline, name), f"pipeline calls {name} but never imports it"
        assert hasattr(reporting, name), f"{name} is not defined in the reporting module"


def test_a_tied_ranking_points_at_the_findings() -> None:
    from app.services.reporting import INDISTINCT_RANKING_POINTER, RANKING_POINTER

    action = f"3 dispersal candidates are listed largest first. {RANKING_POINTER}"
    swapped = reporting.point_away_from_an_indistinct_ranking([action])
    assert swapped[0].endswith(INDISTINCT_RANKING_POINTER)
    assert RANKING_POINTER not in swapped[0]


def test_one_band_says_the_band_separates_nothing() -> None:
    from app.services.reporting import one_band_sentence

    sentence = one_band_sentence(["high"] * 5)
    assert sentence == (
        "All 5 ranked wallets in this case are in the high band, so the band does not separate them: "
        "read the findings first."
    )
    # Composed from the payload, so a mixed case says nothing at all.
    assert one_band_sentence(["high", "high", "medium", "low"]) is None
    assert one_band_sentence(["high"]) is None
    assert one_band_sentence([]) is None
