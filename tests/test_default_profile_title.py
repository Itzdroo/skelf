"""A run that never picked a profile is not an incident response.

The profile defaults to incident_response, so every stranger's run was titled
"Incident Response" and carried that profile's sales sentence. The report now
names what the run is unless the reader chose the profile.
"""

from __future__ import annotations

import networkx as nx

from app.models.schemas import AnalyzeRequest
from app.services.decoder import DecodedTransferEvent
from app.services.heuristics import AnomalyFinding
from app.services.reporting import UseCaseReportBuilder


def _report(*, chosen: bool):
    builder = UseCaseReportBuilder()
    graph = nx.DiGraph()
    event = DecodedTransferEvent(
        tx_hash="0x1",
        block_number=100,
        from_address="0xaa",
        to_address="0xbb",
        amount=1.0,
        token_symbol="ETH",
        asset_standard="NATIVE",
        log_index=0,
        contract_address="0xbb",
        event_type="native_transfer",
        value_raw=10**18,
        decimals=18,
        block_timestamp=1_700_000_000,
    )
    for node in ("0xaa", "0xbb"):
        graph.add_node(node, risk_score=0.1)
    findings = [AnomalyFinding(type="peeling_chain", severity="high", node="0xbb", description="d", evidence={})]
    return builder.build(graph, [event], findings, profile="incident_response", profile_chosen=chosen)


def test_a_defaulted_run_is_a_wallet_trace():
    report = _report(chosen=False)
    assert report.title == "Wallet trace"
    assert "Rapidly reconstruct" not in report.summary


def test_a_chosen_profile_keeps_its_name():
    report = _report(chosen=True)
    assert report.title == "Incident Response"
    assert "Rapidly reconstruct" in report.summary


def test_the_request_defaults_to_not_chosen():
    request = AnalyzeRequest(target="0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea", from_block=1, to_block=2)
    assert request.profile_chosen is False
