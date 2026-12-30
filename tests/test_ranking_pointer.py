"""A case that produced no ranking must not be told to read one."""

from __future__ import annotations

from app.services.reporting import (
    CASE_NOT_RANKED_POINTER,
    RANKING_POINTER,
    point_away_from_a_missing_ranking,
)


def test_the_pointer_is_replaced_when_the_case_scored_nothing() -> None:
    action = f"4 dispersal candidates are listed in value order. {RANKING_POINTER}"
    (fixed,) = point_away_from_a_missing_ranking([action])
    assert CASE_NOT_RANKED_POINTER in fixed
    assert "Read the risk ranking first" not in fixed


def test_other_actions_are_left_alone() -> None:
    actions = ["Export the report payload before widening the block range."]
    assert point_away_from_a_missing_ranking(actions) == actions
