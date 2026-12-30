"""A node's totals and the lines under it have to be the same story.

Poly's root node reported "In 19,430.85 | Out 259,834,451,877.57" with no
outgoing edge drawn at all. The totals came from the whole case and the edges
came from the visible graph, so the payload carried an outflow it never drew: a
report that looks complete and is not. These tests hold the two to each other.
"""

from __future__ import annotations

import pytest

from app.models.schemas import (
    AnalysisMetadata,
    AnomalyFinding,
    DecodedTransferEvent,
    UseCaseReport,
)
from app.services.graph_builder import GraphConstructionFactory
from app.services.serializer import D3PayloadSerializer, TOTALS_PARTIAL_NOTE


def make_event(sender: str, recipient: str, amount: float, block: int, log_index: int = 0) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0x" + "33" * 20,
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address=sender,
        to_address=recipient,
        value_raw=int(amount * 10**6),
        amount=amount,
        token_symbol="USDT",
        decimals=6,
        block_number=block,
        block_timestamp=1_700_000_000 + block,
        tx_hash=f"0x{block:064x}{log_index:04x}",
        log_index=log_index,
    )


def metadata_for(target: str, events: list[DecodedTransferEvent]) -> AnalysisMetadata:
    return AnalysisMetadata(
        target=target,
        target_type="address",
        analysis_profile="incident_response",
        from_block=min(event.block_number for event in events),
        to_block=max(event.block_number for event in events),
        max_depth=1,
        raw_log_count=len(events),
        decoded_event_count=len(events),
        graph_node_count=0,
        graph_link_count=0,
    )


def serialize(events: list[DecodedTransferEvent], target: str, anomalies=None):
    graph = GraphConstructionFactory().build(events, max_depth=1)
    report = UseCaseReport(profile="incident_response", title="Test", summary="Test")
    return D3PayloadSerializer().serialize(
        graph, anomalies=anomalies or [], report=report, metadata=metadata_for(target, events)
    )


def drawn_totals(payload) -> tuple[dict[int, float], dict[int, float]]:
    """What the links actually carry, per node index."""

    shown_in: dict[int, float] = {}
    shown_out: dict[int, float] = {}
    for link in payload.links:
        shown_out[link.source] = shown_out.get(link.source, 0.0) + link.value
        shown_in[link.target] = shown_in.get(link.target, 0.0) + link.value
    return shown_in, shown_out


def test_a_fully_drawn_node_carries_no_partial_flag() -> None:
    root = "0x" + "11" * 20
    first = "0x" + "22" * 20
    second = "0x" + "44" * 20
    events = [
        make_event(root, first, 10.0, 100),
        make_event(first, second, 9.0, 101),
    ]
    payload = serialize(events, root)

    shown_in, shown_out = drawn_totals(payload)
    for index, node in enumerate(payload.nodes):
        assert node.shown_in == pytest.approx(shown_in.get(index, 0.0))
        assert node.shown_out == pytest.approx(shown_out.get(index, 0.0))
        if node.kind == "wallet":
            assert node.shown_out <= node.total_out + 1e-6
            assert node.shown_in <= node.total_in + 1e-6
            if node.shown_out == pytest.approx(node.total_out) and node.shown_in == pytest.approx(node.total_in):
                assert node.totals_partial is False
                assert node.totals_note is None


def test_a_node_whose_outflows_are_not_all_drawn_says_so() -> None:
    # The Poly shape: the node the report is about has outflows the visible graph
    # never draws. The number stays, because it is the case's number, but it may
    # not stand there as if the lines under it added up to it.
    root = "0x" + "11" * 20
    middle = "0x" + "55" * 20
    events = [make_event(root, middle, 500.0, 100)]
    events += [make_event(middle, "0x" + f"{i:040x}", float(i), 100 + i) for i in range(1, 6)]
    payload = serialize(
        events,
        root,
        anomalies=[
            AnomalyFinding(
                type="peeling_chain",
                severity="high",
                description="The root passed value on to one wallet.",
                node=root,
                path=[root],
            )
        ],
    )

    shown_in, shown_out = drawn_totals(payload)
    middle_node = next(node for node in payload.nodes if node.id == middle)
    index = payload.nodes.index(middle_node)

    assert middle_node.total_out == pytest.approx(15.0)
    assert middle_node.shown_out == pytest.approx(shown_out.get(index, 0.0))
    assert middle_node.shown_out < middle_node.total_out, "the outflows are outside the visible graph"
    assert middle_node.totals_partial is True
    assert middle_node.totals_note == TOTALS_PARTIAL_NOTE


def test_the_node_detail_line_marks_a_partial_total_too() -> None:
    # The field is the record; the detail line is what a reader sees on the node.
    root = "0x" + "11" * 20
    middle = "0x" + "55" * 20
    events = [make_event(root, middle, 500.0, 100)]
    events += [make_event(middle, "0x" + f"{i:040x}", float(i), 100 + i) for i in range(1, 6)]
    payload = serialize(
        events,
        root,
        anomalies=[
            AnomalyFinding(
                type="peeling_chain",
                severity="high",
                description="The root passed value on to one wallet.",
                node=root,
            )
        ],
    )
    middle_node = next(node for node in payload.nodes if node.id == middle)
    assert middle_node.totals_partial is True
    assert "the graph draws less than this" in (middle_node.detail or "")
    root_node = next(node for node in payload.nodes if node.id == root)
    assert root_node.totals_partial is False
    assert "the graph draws less than this" not in (root_node.detail or "")
