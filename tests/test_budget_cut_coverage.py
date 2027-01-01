from __future__ import annotations

from app.services.coverage import build_coverage


class Result:
    """The fields coverage reads, and nothing else."""

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


def test_a_budget_cut_is_its_own_reason_and_keeps_the_users_count() -> None:
    # 361 blocks asked for, 200 read because that is what one trace fits. The
    # reason must not read as the deployment's cap or as a provider refusing:
    # the reader can act on a budget cut by asking for a narrower window.
    result = Result(
        blocks_requested=361,
        blocks_read_for_tokens=200,
        blocks_not_read_reason="budget",
        block_range_cap=100,
        raw_logs=[],
        queried_addresses=set(),
        discovered_addresses=set(),
    )
    coverage = build_coverage(result, [], root="0x" + "1" * 40)
    assert coverage.blocks_requested == 361
    assert coverage.blocks_read_for_tokens == 200
    assert coverage.blocks_not_read == 161
    assert coverage.blocks_not_read_reason == "budget"
    assert "larger than one trace's budget" in coverage.window_cut_note
    assert "200 of the 361" in coverage.window_cut_note


def test_a_budget_cut_is_not_dressed_as_a_deployment_cap() -> None:
    result = Result(
        blocks_requested=100,
        blocks_read_for_tokens=40,
        blocks_not_read_reason="budget",
        block_range_cap=100,
        raw_logs=[],
        queried_addresses=set(),
        discovered_addresses=set(),
    )
    coverage = build_coverage(result, [], root="0x" + "1" * 40)
    assert "caps a trace" not in coverage.window_cut_note
