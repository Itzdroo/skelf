"""The note says where the ranked wallets sit, and "downstream" was not true.

The ranking service writes "N wallets ranked downstream of the exit hop." On the
documented Ethereum case four of the five ranked wallets were paid by the traced
wallet directly, in one transaction, and the exit hop received one of the fifteen
units and passed a fraction on. A reader takes "downstream" to mean the money ran
through the exit hop, when the exit hop is a minor sibling.

The sentence is rewritten from the graph the payload carries, and it says it is
the graph's count: the graph draws less than the case, so a wallet with no drawn
payment is not a wallet with no payment.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.services.reporting import where_the_ranked_wallets_sit

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"

NOTE = "5 wallets ranked downstream of the exit hop. Scores use only the transfer behaviour of each wallet."


def _graph(payers: dict[str, str]):
    """Nodes and links for ranked wallets, each paid by root, hop, or nobody."""

    nodes = [{"id": "root"}, {"id": "hop"}]
    links = []
    for index, (address, payer) in enumerate(payers.items(), start=1):
        nodes.append({"id": address})
        if payer == "none":
            continue
        transaction = len(nodes)
        nodes.append({"id": f"tx:{index}"})
        links.append({"source": 0 if payer == "root" else 1, "target": transaction})
        links.append({"source": transaction, "target": len(nodes) - 2})
    return nodes, links


def test_a_ranking_that_is_not_all_downstream_says_so_with_counts() -> None:
    nodes, links = _graph({"0xa": "root", "0xb": "root", "0xc": "hop", "0xd": "none", "0xe": "none"})
    ranking = [SimpleNamespace(address=address) for address in ("0xa", "0xb", "0xc", "0xd", "0xe")]
    line = where_the_ranked_wallets_sit(
        NOTE, nodes=nodes, links=links, root="root", exit_hop="hop", ranking=ranking
    )
    assert "downstream of the exit hop" not in line
    assert "5 wallets ranked." in line
    assert "The graph shows 2 of them paid by the traced wallet directly and 1 by the exit hop" in line
    assert "not a list of wallets the money reached through the exit hop" in line


def test_a_ranking_that_is_all_downstream_keeps_the_sentence() -> None:
    nodes, links = _graph({"0xa": "hop", "0xb": "hop"})
    ranking = [SimpleNamespace(address=address) for address in ("0xa", "0xb")]
    line = where_the_ranked_wallets_sit(
        "2 wallets ranked downstream of the exit hop. Scores use only the transfer behaviour.",
        nodes=nodes,
        links=links,
        root="root",
        exit_hop="hop",
        ranking=ranking,
    )
    assert line.startswith("2 wallets ranked downstream of the exit hop.")


def test_the_documented_payload_no_longer_claims_they_are_all_downstream() -> None:
    payload = json.loads(PAYLOAD.read_text())
    ranking = [SimpleNamespace(address=row["address"]) for row in payload["ml_risk"]["ranking"]]
    line = where_the_ranked_wallets_sit(
        payload["ml_risk"]["note"],
        nodes=payload["nodes"],
        links=payload["links"],
        root=payload["metadata"]["target"],
        exit_hop=payload["ml_risk"]["exit_hop"]["address"],
        ranking=ranking,
    )
    assert "downstream of the exit hop" not in line
    assert "paid by the traced wallet directly" in line
    # The count is the graph's, and the sentence says so rather than implying the
    # payload knows about every payment.
    assert "The graph shows" in line


def test_the_note_reader_accepts_the_models_a_live_run_carries() -> None:
    """A live payload's nodes and links are models, not dicts.

    The first version of this read them with .get() and every live analysis
    answered 500 "the analysis stopped unexpectedly" - a defect the dict-shaped
    fixture could not see, because the fixture is what a stored payload looks like.
    """

    from app.models.schemas import GraphLink, GraphNode

    nodes = [
        GraphNode(id="root", label="root", kind="wallet"),
        GraphNode(id="hop", label="hop", kind="wallet"),
        GraphNode(id="0xa", label="a", kind="wallet"),
        GraphNode(id="tx:1", label="tx", kind="transaction"),
    ]
    links = [
        GraphLink(source=0, target=3, kind="wallet_to_transaction", value=1.0, tx_hash="0x1", token="AAA"),
        GraphLink(source=3, target=2, kind="transaction_to_wallet", value=1.0, tx_hash="0x1", token="AAA"),
    ]
    line = where_the_ranked_wallets_sit(
        NOTE,
        nodes=nodes,
        links=links,
        root="root",
        exit_hop="hop",
        ranking=[SimpleNamespace(address="0xa")],
    )
    assert "paid by the traced wallet directly" in line
