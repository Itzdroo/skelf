"""One wallet is one row, whatever casing the provider returned.

Ethereum addresses are case-insensitive and the checksum casing is a display
detail. Providers are not consistent about it: one transfer comes back
checksummed, the next lowercase. Keying nodes and candidate rows on the raw
string made the Relay case draw one wallet twice, count three recipients where
there were two, and list the same wallet on two rows of the case file with
identical value and hops.
"""

from __future__ import annotations

from app.core.addressing import address_key
from app.models.schemas import AnomalyFinding, DecodedTransferEvent
from app.services.graph_builder import GraphConstructionFactory
from app.services.reporting import UseCaseReportBuilder

ROOT = "0x4cd00e387622c35bddb9b4c962c136462338bc31"
WALLET = "0xF12f96d0F31614b8Da5853D8Ab8Bf80B2B8d6436"
WALLET_LOWER = WALLET.lower()
DOWNSTREAM = "0x225a38bc71102999Dd13478BFaBD7c4d53f2DC17"


def transfer(
    *,
    sender: str,
    recipient: str,
    amount: float,
    log_index: int,
    symbol: str = "USDC",
    block: int = 26756069,
) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address="0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address=sender,
        to_address=recipient,
        value_raw=int(amount * 1e6),
        amount=amount,
        token_symbol=symbol,
        decimals=6,
        block_number=block,
        block_timestamp=1_700_000_000,
        tx_hash=f"0x{log_index:064x}",
        log_index=log_index,
    )


def mixed_case_events() -> list[DecodedTransferEvent]:
    return [
        transfer(sender=ROOT, recipient=WALLET, amount=53.4457, log_index=1),
        transfer(sender=ROOT, recipient=WALLET_LOWER, amount=84075.200391, log_index=2),
        transfer(sender=WALLET, recipient=DOWNSTREAM, amount=50000.0, log_index=3),
        transfer(sender=WALLET_LOWER, recipient=DOWNSTREAM.lower(), amount=10000.0, log_index=4),
    ]


def test_address_key_is_case_insensitive_for_hex_and_exact_for_base58() -> None:
    assert address_key(WALLET) == address_key(WALLET_LOWER)
    tron = "TVjwYFzwVxL7VWhpHJYNBsF8Pv79eDsoqF"
    assert address_key(tron) == tron


def test_one_wallet_is_one_node() -> None:
    graph = GraphConstructionFactory().build(mixed_case_events(), max_depth=2)
    wallets = [n for n, data in graph.nodes(data=True) if data.get("kind") != "transaction"]
    assert len(wallets) == 3
    assert len({address_key(w) for w in wallets}) == 3
    # The first spelling seen is what the node is called, so the display keeps
    # the checksum casing rather than degrading to lowercase.
    assert WALLET in graph.nodes


def test_the_totals_of_a_wallet_are_not_split_between_spellings() -> None:
    graph = GraphConstructionFactory().build(mixed_case_events(), max_depth=2)
    assert round(graph.nodes[WALLET]["total_in"], 4) == round(53.4457 + 84075.200391, 4)


def test_the_recipient_count_counts_wallets_not_spellings() -> None:
    events = mixed_case_events()
    graph = GraphConstructionFactory().build(events, max_depth=2)
    report = UseCaseReportBuilder().build(
        graph,
        events,
        [],
        profile="incident_response",
        root_target=ROOT,
    )
    # The root pays one wallet, and that wallet pays one more: two recipients,
    # not three, and not four.
    assert report.key_metrics["recipient_count"] == 2


def test_the_case_file_lists_a_wallet_once() -> None:
    events = mixed_case_events()
    graph = GraphConstructionFactory().build(events, max_depth=2)
    report = UseCaseReportBuilder().build(
        graph,
        events,
        [
            AnomalyFinding(
                type="peeling_chain",
                severity="high",
                description="value left the wallet as soon as it arrived",
                node=WALLET,
                path=[ROOT, WALLET],
            )
        ],
        profile="incident_response",
        root_target=ROOT,
    )
    keys = [address_key(row.address) for row in report.ranked_dispersal_candidates]
    assert len(keys) == len(set(keys)), keys
    assert keys.count(address_key(WALLET)) <= 1


def test_the_hop_prints_the_wallets_own_spelling() -> None:
    """The headline row can be a native transfer, whose address is lowercase."""

    from app.services.pipeline import hop_in_graph_spelling

    graph = GraphConstructionFactory().build(mixed_case_events(), max_depth=2)
    # The native row that wins the hop carries the lowercase form; the card must
    # still print the wallet as the graph knows it.
    assert hop_in_graph_spelling(graph, WALLET_LOWER) == WALLET
    assert hop_in_graph_spelling(graph, DOWNSTREAM.lower()) == DOWNSTREAM
    # A TRON address keeps its own case, and an unknown address is left alone.
    assert hop_in_graph_spelling(graph, "TVjwYFzwVxL7VWhpHJYNBsF8Pv79eDsoqF") == "TVjwYFzwVxL7VWhpHJYNBsF8Pv79eDsoqF"
