"""A refused case is in no rate at all: not the denominator, not the numerator, not a zero.

The gate that refuses a non-victim root exists so a wrong root cannot flatter the
number. It only works if a refusal is absent from every rate rather than counted
as a miss, and if "the provider would not answer" stays separate from "the window
was quiet".
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from eval_harness import split_rates


def row(case_id, *, in_graph, top5=False, held_out=True):
    return {
        "id": case_id,
        "attacker_in_graph": in_graph,
        "in_top_5": top5,
        "held_out": held_out,
    }


def test_refusals_are_in_no_rate_and_quiet_is_not_refused():
    held = [row("hit", in_graph=True, top5=True), row("miss", in_graph=True), row("absent", in_graph=False)]
    skipped = [
        {"id": "refused-root", "why": "no evidence in window: the root shows no token transfer"},
        {"id": "refused-provider", "why": "window not covered: provider refused a chunk at 1"},
    ]
    rates = split_rates(held, skipped)

    assert rates["model_side"]["cases"] == 2
    assert rates["model_side"]["top5_hits"] == 1
    assert rates["corpus_side"]["attacker_absent"] == 1
    assert rates["corpus_side"]["no_evidence_in_window"] == 1
    assert rates["not_measured"]["window_not_covered"] == 1

    everything_scored = rates["model_side"]["answered_by"] + rates["corpus_side"]["cases_absent"]
    for refused in ("refused-root", "refused-provider"):
        assert refused not in everything_scored
        assert refused not in rates["corpus_side"]["cases_no_evidence"] or refused == "refused-root"

    # A quiet window is a corpus fact; a refused read is a missing measurement.
    assert "refused-provider" not in rates["corpus_side"]["cases_no_evidence"]
    assert "refused-root" in rates["corpus_side"]["cases_no_evidence"]
