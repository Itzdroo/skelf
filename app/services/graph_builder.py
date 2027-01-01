from __future__ import annotations

import networkx as nx

from app.core.addressing import address_key
from app.models.schemas import DecodedTransferEvent


class GraphConstructionFactory:
    def build(self, events: list[DecodedTransferEvent], *, max_depth: int = 4) -> nx.MultiDiGraph:
        capped_depth = min(max_depth, 4)
        graph = nx.MultiDiGraph()
        # One node per wallet. Providers return the same address checksummed in
        # one row and lowercase in the next, and keying nodes on the raw string
        # made two nodes for one wallet: the canvas drew it twice, the recipient
        # count said three where there were two, and the case file listed it on
        # two rows with identical value and hops. The first spelling seen is what
        # the node is called; identity is address_key().
        node_for: dict[str, str] = {}
        for event in events:
            if event.depth > capped_depth:
                continue
            sender = self._node_for(graph, node_for, event.from_address)
            recipient = self._node_for(graph, node_for, event.to_address)
            graph.add_edge(
                sender,
                recipient,
                weight=event.amount,
                token=event.token_symbol,
                contract_address=event.contract_address,
                asset_standard=event.asset_standard,
                event_type=event.event_type,
                token_id=event.token_id,
                timestamp=event.block_timestamp,
                block_number=event.block_number,
                tx_hash=event.tx_hash,
                tx_hashes=[event.tx_hash],
                transfer_count=1,
                transfers=[event.model_dump()],
            )
            graph.nodes[sender]["total_out"] += event.amount
            graph.nodes[recipient]["total_in"] += event.amount
        return graph

    @staticmethod
    def _node_for(graph: nx.MultiDiGraph, node_for: dict[str, str], address: str) -> str:
        """The node id for a wallet, creating it on the first spelling seen."""

        key = address_key(address)
        existing = node_for.get(key)
        if existing is not None:
            return existing
        node_for[key] = address
        graph.add_node(address, label=short_address(address), total_in=0.0, total_out=0.0)
        return address


def short_address(address: str) -> str:
    if len(address) <= 12:
        return address
    return f"{address[:6]}...{address[-4:]}"
