from __future__ import annotations

import re

from collections import Counter, defaultdict
from typing import Any

# Where to start reading, in the recommended actions. A case that produced no
# ranking must not point at one: on the Euler trace the page said "no wallet is
# scored on this case" while the actions above told the reader to read the risk
# ranking first, which is the sort of contradiction a reader screenshots.
RANKING_POINTER = (
    "Read the risk ranking first: this list and the risk ranking answer different questions, and the wallet "
    "to open first is the top of the risk ranking, not the top of this list."
)
NO_RANKING_ON_CHAIN_POINTER = "On this chain the report ranks nothing, so read the rule findings and the exit hop."
MODEL_NOT_INSTALLED_POINTER = (
    "No wallet is scored in this build - the ranking model is not installed - so read the exit hop "
    "and the rule findings rather than a ranking."
)
CASE_NOT_RANKED_POINTER = (
    "The report scores no wallet on this case, so read the structural order and the rule findings rather "
    "than a ranking."
)


INDISTINCT_RANKING_POINTER = (
    "The top of the risk ranking is one band, not an order: those wallets share a score, so the ranking does not "
    "say which to open first. Read the rule findings first - a finding is evidence about a wallet, and a score "
    "is only a reason to look at one."
)


def one_band_sentence(bands: list[str]) -> str | None:
    """One sentence when every ranked wallet falls in the same band.

    The pointer covers two rows sharing a score. It says nothing about a case
    where all five ranked wallets are in the high band, and there the band column
    separates nothing while the calibration sentence above it - how often ordinary
    wallets land in high - invites a reader to think it does. Composed from the
    payload's own bands, so it stays true when they differ.
    """

    named = [str(band).strip().lower() for band in bands if str(band).strip()]
    if len(named) < 2 or len(set(named)) != 1:
        return None
    count = len(named)
    band = named[0]
    return (
        f"All {count} ranked wallets in this case are in the {band} band, so the band does not separate them: "
        "read the findings first."
    )


def where_the_ranked_wallets_sit(
    note: str,
    *,
    nodes: list,
    links: list,
    root: str,
    exit_hop: str,
    ranking: list,
) -> str:
    """Say where the ranked wallets actually sit, when "downstream" is not true.

    The ranking service writes "N wallets ranked downstream of the exit hop." On
    the documented Ethereum case that was false: four of the five ranked wallets
    were paid by the traced wallet directly, in one transaction, and the exit hop
    received one of the fifteen units and passed a fraction on. A reader takes
    "downstream" to mean the money ran through the exit hop, when the exit hop is
    a minor sibling and the hub and router were paid directly.

    So the sentence is rewritten from the graph the payload carries: how many of
    the ranked wallets the traced wallet paid itself, and how many the exit hop
    paid. A wallet the drawn graph shows no payment into is counted as neither -
    the graph draws less than the case, so absence is not evidence of no payment.
    """

    if not note or not ranking:
        return note
    claimed = re.compile(r"\b(\d+) wallets ranked downstream of the exit hop\.")
    match = claimed.search(note)
    if not match:
        return note

    # The payload's nodes and links arrive as models on a live run and as dicts
    # when a stored payload is read back, so both shapes are read here. A dict-only
    # reader raised AttributeError on every live analysis.
    def field(obj, name, default=None):
        if isinstance(obj, dict):
            return obj.get(name, default)
        return getattr(obj, name, default)

    index_of = {str(field(node, "id", "")).lower(): position for position, node in enumerate(nodes)}
    incoming: dict[int, list[int]] = {}
    for link in links:
        incoming.setdefault(int(field(link, "target", -1)), []).append(int(field(link, "source", -1)))
    ids = [str(field(node, "id", "")).lower() for node in nodes]
    root_key = str(root).lower()
    hop_key = str(exit_hop).lower()

    def payer_keys(position: int) -> set[str]:
        """Who paid this node: the traced wallet, the exit hop, or a transaction."""

        keys: set[str] = set()
        for source in incoming.get(position, []):
            key = ids[source] if 0 <= source < len(ids) else ""
            if key in {root_key, hop_key}:
                keys.add(key)
                continue
            # A transaction node: its own incoming edges are the payers.
            for grand in incoming.get(source, []):
                grand_key = ids[grand] if 0 <= grand < len(ids) else ""
                if grand_key in {root_key, hop_key}:
                    keys.add(grand_key)
        return keys

    direct = 0
    through_hop = 0
    for row in ranking:
        address = str(getattr(row, "address", "") or "").lower()
        position = index_of.get(address)
        if position is None:
            continue
        payers = payer_keys(position)
        if root_key in payers:
            direct += 1
        if hop_key in payers:
            through_hop += 1

    total = len(ranking)
    if not direct:
        # Nothing contradicts the claim, so it stands.
        return note

    # Counted from the drawn graph, and the sentence says so: the graph draws less
    # than the case, so a wallet it shows no payment into is not a wallet with no
    # payment, and a bare count would claim more than the payload supports.
    if through_hop:
        replacement = (
            f"{total} wallets ranked. The graph shows {direct} of them paid by the traced wallet directly "
            f"and {through_hop} by the exit hop, so this is not a list of wallets the money reached through "
            "the exit hop."
        )
    else:
        replacement = (
            f"{total} wallets ranked. The graph shows {direct} of them paid by the traced wallet directly, "
            "not through the exit hop."
        )
    return claimed.sub(replacement, note, count=1)


def point_away_from_an_indistinct_ranking(actions: list[str]) -> list[str]:
    """Swap the ranking pointer when the top of the ranking is a band, not an order.

    A document that tells a reader to open the top of the ranking first is
    sending them to a tie-break when the top rows share a score - and on the
    documented case the second wallet is the only one the case has a finding
    about, so the instruction pointed away from the one wallet with evidence.
    """

    return [a.replace(RANKING_POINTER, INDISTINCT_RANKING_POINTER) if RANKING_POINTER in a else a for a in actions]


def point_away_from_a_missing_ranking(actions: list[str]) -> list[str]:
    """Swap the ranking pointer for the no-ranking one on a case with no scores."""

    return [a.replace(RANKING_POINTER, CASE_NOT_RANKED_POINTER) if RANKING_POINTER in a else a for a in actions]

import networkx as nx

from app.core.addressing import address_key

from app.services.heuristics import PARTIAL_NOTE
from app.models.schemas import (
    AnalysisProfile,
    AnomalyFinding,
    DecodedTransferEvent,
    ProtocolRoleFinding,
    RankedDispersalCandidate,
    UseCaseReport,
)
from app.services.plain_text import agree, count


def _amount_text(amount: float) -> str:
    """An amount, at four decimals unless that would print a movement as nothing.

    Row 5 of a saved case read "0.0000 ETH received" for a transfer that moved
    value: it counted as an asset and as a transfer, and the figure beside them
    said zero. Below a hundredth of a unit the figure keeps six significant
    digits instead, which shows that something moved without claiming a
    precision the read does not have.
    """

    if amount and abs(amount) < 0.0001:
        # No exponent: "4e-05" is not an amount a reader checks at a glance, and
        # the rest of this module avoids it for the same reason.
        text = f"{amount:.10f}".rstrip("0")
        return text if not text.endswith(".") else f"{text}0"
    return f"{amount:,.4f}"


def _asset_phrase(totals: dict[tuple[str, str], float], counts: dict[tuple[str, str], int]) -> str:
    """One wallet's movements, named per asset rather than summed into one figure.

    A wallet's inflow is not one number. On the documented case the same wallet
    receives BSIDE units and Blur Pool amounts, and a single total printed beside
    one unit is a false claim about the other: the row said "9.0000 Blur Pool
    received" when the 9 was a count of ERC-721 transfers. A non-fungible row is
    counted in units, never dressed as an amount.
    """

    parts: list[str] = []
    for (symbol, standard), amount in sorted(totals.items(), key=lambda item: (-item[1], item[0][0])):
        if standard in {"ERC721", "TRC721"}:
            units = counts.get((symbol, standard), 0)
            parts.append(f"{units} {symbol} (ERC-721 units)")
        else:
            parts.append(f"{_amount_text(amount)} {symbol}")
    return " and ".join(parts)


def window_qualifier(coverage: Any | None, blocks: list[int]) -> str:
    """The shortest true statement of how much of the window a total rests on.

    A number in a case file is a claim about what was read, so it carries that in
    its own sentence rather than in a coverage block a reader can skip: "7
    recipients in the 6 blocks read (16905890-16905894)" cannot be repeated
    without the reader also repeating how little was read.

    The numbers come from the same coverage object the coverage block prints, so
    the sentence and the block cannot drift apart. When part of the requested
    window was not read, the sentence says both numbers rather than the smaller
    one alone.
    """

    if not blocks:
        return ""
    first, last = min(blocks), max(blocks)
    span = last - first + 1
    read = int(getattr(coverage, "blocks_read_for_tokens", 0) or 0)
    requested = int(getattr(coverage, "blocks_requested", 0) or 0)
    # The locator is the blocks the events fell in, and it is printed only when
    # that is the same thing as the count: "5 of 368 blocks read (20331573-
    # 20331573)" pairs a five-block read with a one-block range and reads as a
    # contradiction. When the two differ the coverage block carries the range.
    where = f" ({first}-{last})" if (span == read or not read) else ""
    if read and requested and read < requested:
        return f"in the {read} of {requested} blocks read{where}"
    count = read or span
    return f"in the {count} block{'s' if count != 1 else ''} read{where}"


def _wallet_movement(events: list[DecodedTransferEvent], wallet: str) -> str:
    """What this wallet received and sent on in the window, per asset."""

    address = str(wallet).lower()
    inflow: dict[tuple[str, str], float] = {}
    outflow: dict[tuple[str, str], float] = {}
    in_counts: dict[tuple[str, str], int] = {}
    out_counts: dict[tuple[str, str], int] = {}
    for event in events:
        # The contract's own name when it gave one: on the documented case the
        # placeholder TKN-000000 is a debugging handle, and the caption above the
        # graph already calls that token Blur Pool.
        label = str(getattr(event, "token_name", None) or event.token_symbol or "")
        key = (label, str(event.asset_standard or "").upper())
        if str(event.to_address or "").lower() == address:
            inflow[key] = inflow.get(key, 0.0) + float(event.amount)
            in_counts[key] = in_counts.get(key, 0) + 1
        if str(event.from_address or "").lower() == address:
            outflow[key] = outflow.get(key, 0.0) + float(event.amount)
            out_counts[key] = out_counts.get(key, 0) + 1
    received = _asset_phrase(inflow, in_counts) or "nothing"
    sent = _asset_phrase(outflow, out_counts) or "nothing"
    return f"{received} received, {sent} sent on"


def _format_value(value: float, unit: str = "tokens") -> str:
    """An amount as the card prints it: dollars above 100, units below.

    ``unit`` is the noun the amount is denominated in. A case that moved the
    chain's own coin says so, because "88,752.6975 tokens" beside a native row
    reads as a token transfer of something that is not a token.
    """

    if value <= 0:
        return "nothing"
    if value > 100:
        return f"${value:,.2f}"
    return f"{value:,.4f} {unit}"


def native_only(events: list[DecodedTransferEvent]) -> bool:
    """True when every row in the case is a native value movement.

    The trace reads native value in a window that moved no token at all, and in a
    mixed window for the traced wallet only, so this is also the answer to "did the
    token read come back empty", which is
    what the report has to say out loud: an empty findings panel and a case that
    followed ETH look the same otherwise.
    """

    return bool(events) and all(event.asset_standard == "NATIVE" for event in events)


def native_unit(events: list[DecodedTransferEvent]) -> str:
    """The noun a case's amounts are printed in.

    A case that moved one fungible token names it, because "9.0000 tokens
    received" tells a reader nothing about what the 9 is. A case that moved two,
    or only non-fungible units, keeps the generic word: a name that is right for
    one row and wrong for the next is worse than no name at all.
    """

    if native_only(events):
        symbols = sorted({event.token_symbol for event in events})
        return symbols[0] if len(symbols) == 1 else "native units"
    fungible = [
        event
        for event in events
        if str(getattr(event, "asset_standard", "") or "").upper() in {"ERC20", "TRC20"}
        and str(event.token_symbol or "").strip()
    ]
    symbols = sorted({event.token_symbol for event in fungible})
    if len(symbols) != 1:
        return "tokens"
    # A contract that answers no symbol may still name itself. The name is the
    # contract's claim, and a row that says "9.0000 Blur Pool received" attributes
    # it to the contract in the same breath as it prints the amount.
    names = sorted({str(event.token_name) for event in fungible if getattr(event, "token_name", None)})
    if len(names) == 1:
        return names[0]
    return symbols[0]


def amount_unit_line(events: list[DecodedTransferEvent]) -> tuple[str | None, str | None]:
    """The name and the sentence a case's amounts are printed in.

    The canvas prints amounts with no suffix, so the page says the unit once. A
    contract that answers a symbol is named by it. A contract that answers none is
    named by what it calls itself, attributed to the contract rather than asserted,
    with the address a reader can look up. A contract that answers neither is
    described by its address alone.
    """

    fungible = [
        event
        for event in events
        if str(getattr(event, "asset_standard", "") or "").upper() in {"ERC20", "TRC20"}
    ]
    if not fungible:
        # A case that moved the chain's own coin has no token contract to name,
        # and returning nothing here left the caption silent on exactly the
        # cases where the amounts are largest: a Phemex trace printed seven
        # million with no unit beside it.
        native = [
            event
            for event in events
            if str(getattr(event, "asset_standard", "") or "").upper() == "NATIVE"
        ]
        symbols = sorted({str(event.token_symbol or "") for event in native if event.token_symbol})
        if len(symbols) == 1:
            return symbols[0], f"Amounts are in {symbols[0]}, the chain's own coin rather than a token."
        return None, None
    contracts = {str(event.contract_address or "").lower() for event in fungible}
    if len(contracts) != 1:
        # A case that moved the coin and more than one token has no single unit,
        # and naming one of them would mislabel the rest. Silent was worse: the
        # caption said nothing at all on a case whose amounts are the largest in
        # the product, so it now names the assets and says why no unit applies.
        return None, _mixed_asset_line(events)
    # The first spelling seen, not the lowered one: an address prints in the case
    # the decoder gave it, and the canvas labels use that same spelling.
    contract = next((str(event.contract_address) for event in fungible if event.contract_address), "")
    symbols = sorted({str(event.token_symbol or "") for event in fungible if event.token_symbol})
    names = sorted({str(event.token_name) for event in fungible if getattr(event, "token_name", None)})
    # Six characters at each end, the same shape the canvas uses for an address,
    # so the line and the labels name the contract the same way.
    shown = f"0x{contract[2:8]}\u2026{contract[-6:]}" if len(contract) >= 42 else contract
    if len(symbols) == 1 and not symbols[0].startswith("TKN-"):
        return symbols[0], f"Amounts are in {symbols[0]} ({shown})."
    if len(names) == 1:
        return names[0], f"Amounts are in the token at {shown}, which the contract names {names[0]} and gives no symbol."
    return None, f"Amounts are in the token at {shown}, which gives neither a symbol nor a name."


class UseCaseReportBuilder:
    def build(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        anomalies: list[AnomalyFinding],
        *,
        profile: AnalysisProfile,
        root_target: str | None = None,
        partial_wallets: frozenset[str] = frozenset(),
        coverage: Any | None = None,
        ranking_available: bool = True,
        model_installed: bool = True,
        exchange_addresses: frozenset[str] = frozenset(),
        profile_chosen: bool = True,
    ) -> UseCaseReport:
        # The traced address is an input, not a discovered role. Incident
        # response treats it as the victim, so it is excluded there; the audit
        # and compliance profiles review the root itself, so its labels stand.
        protocol_roles = self.detect_protocol_roles(
            graph,
            events,
            root_target=root_target if profile == "incident_response" else None,
        )
        self.annotate_graph(graph, protocol_roles, anomalies)

        if profile == "defi_audit":
            return self._defi_audit_report(
                graph, events, anomalies, protocol_roles, exchange_addresses=exchange_addresses
            )
        if profile == "compliance_reporting":
            return self._compliance_report(
                graph, events, anomalies, protocol_roles, exchange_addresses=exchange_addresses
            )
        return self._incident_response_report(
            graph,
            events,
            anomalies,
            protocol_roles,
            root_target=root_target,
            partial_wallets=partial_wallets,
            coverage=coverage,
            ranking_available=ranking_available,
            model_installed=model_installed,
            exchange_addresses=exchange_addresses,
            profile_chosen=profile_chosen,
        )

    @staticmethod
    def _native_case_line(events: list[DecodedTransferEvent]) -> str | None:
        """The sentence a native-only case has to carry, or None on a token case.

        Without it an empty token read and a case that followed the chain's own
        coin are the same picture, and a reader has no way to tell that the
        money in front of them moved as ETH rather than as a token.
        """

        if not native_only(events):
            return None
        unit = native_unit(events)
        return (
            f"This window moved no token transfers, so the trace follows {unit} itself: normal and internal "
            f"transactions, marked native rather than as token transfers. Every {unit} link is value moved in "
            "the chain's own coin, not a token."
        )

    @staticmethod
    def _exchange_tag_line(
        exchange_roles: list[ProtocolRoleFinding], exchange_addresses: frozenset[str]
    ) -> str:
        """What an exchange candidate is, said plainly.

        The role is behavioural: a wallet that takes in and pays out across many
        counterparties looks like an exchange whether or not anyone has named it.
        Only a registry entry turns that into a compliance team to write to, and
        a line that counts exchange candidates beside a line that says no
        exchange was identified reads as a contradiction unless it says so.
        """

        tagged = count(len(exchange_roles), "wallet")
        verb = agree(len(exchange_roles), "carries", "carry")
        named = [r for r in exchange_roles if r.address.lower() in exchange_addresses]
        if not named:
            return (
                f"{tagged} {verb} an exchange-like tag. The tag is behavioural: none of them is a named "
                "exchange in our list, so no freeze letter is addressed to one."
            )
        return (
            f"{tagged} {verb} an exchange-like tag, and {count(len(named), 'named exchange')} "
            f"{agree(len(named), 'is', 'are')} in our list; the freeze request is addressed from there."
        )

    def detect_protocol_roles(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        *,
        root_target: str | None = None,
    ) -> list[ProtocolRoleFinding]:
        """Classify wallets by structural role.

        ``root_target`` is skipped when the caller passes it; the report builder
        does that for the incident-response profile, where the root is the
        victim rather than a wallet under review.
        """
        tokens_by_node: dict[str, set[str]] = defaultdict(set)
        blocks_by_node: dict[str, set[int]] = defaultdict(set)
        txs_by_node: dict[str, set[str]] = defaultdict(set)

        for event in events:
            for address in (event.from_address, event.to_address):
                tokens_by_node[address].add(event.token_symbol)
                blocks_by_node[address].add(event.block_number)
                txs_by_node[address].add(event.tx_hash)

        roles: list[ProtocolRoleFinding] = []
        root_key = root_target.lower() if root_target else None
        for node in graph.nodes:
            if root_key is not None and str(node).lower() == root_key:
                continue
            in_degree = graph.in_degree(node)
            out_degree = graph.out_degree(node)
            total_in = float(graph.nodes[node].get("total_in", 0.0))
            total_out = float(graph.nodes[node].get("total_out", 0.0))
            token_count = len(tokens_by_node.get(node, set()))
            tx_count = len(txs_by_node.get(node, set()))
            balance_ratio = min(total_in, total_out) / max(total_in, total_out) if max(total_in, total_out) else 0.0
            unique_counterparties = len(set(graph.predecessors(node))) + len(set(graph.successors(node)))

            if in_degree >= 2 and out_degree >= 2 and token_count >= 2 and balance_ratio >= 0.2:
                roles.append(
                    ProtocolRoleFinding(
                        address=node,
                        role="liquidity_pool_candidate",
                        confidence=min(0.95, 0.45 + (token_count * 0.08) + (balance_ratio * 0.25)),
                        evidence={
                            "in_degree": in_degree,
                            "out_degree": out_degree,
                            "token_count": token_count,
                            "balance_ratio": round(balance_ratio, 4),
                            "tx_count": tx_count,
                        },
                    )
                )
            if in_degree >= 4 and out_degree >= 4 and unique_counterparties >= 8 and balance_ratio >= 0.4:
                roles.append(
                    ProtocolRoleFinding(
                        address=node,
                        role="exchange_candidate",
                        confidence=min(0.96, 0.5 + (unique_counterparties * 0.03) + (balance_ratio * 0.2)),
                        evidence={
                            "in_degree": in_degree,
                            "out_degree": out_degree,
                            "unique_counterparties": unique_counterparties,
                            "balance_ratio": round(balance_ratio, 4),
                            "tx_count": tx_count,
                        },
                    )
                )
            if in_degree >= 4 and out_degree >= 4 and unique_counterparties >= 6 and balance_ratio >= 0.5:
                roles.append(
                    ProtocolRoleFinding(
                        address=node,
                        role="bridge_candidate",
                        confidence=min(0.93, 0.48 + (unique_counterparties * 0.03) + (balance_ratio * 0.18)),
                        evidence={
                            "in_degree": in_degree,
                            "out_degree": out_degree,
                            "unique_counterparties": unique_counterparties,
                            "balance_ratio": round(balance_ratio, 4),
                            "tx_count": tx_count,
                        },
                    )
                )
            elif out_degree >= 4 and token_count >= 2:
                roles.append(
                    ProtocolRoleFinding(
                        address=node,
                        role="swap_router_candidate",
                        confidence=min(0.9, 0.4 + (out_degree * 0.05) + (token_count * 0.08)),
                        evidence={
                            "out_degree": out_degree,
                            "token_count": token_count,
                            "block_count": len(blocks_by_node.get(node, set())),
                            "tx_count": tx_count,
                        },
                    )
                )

            if out_degree > 5:
                roles.append(
                    ProtocolRoleFinding(
                        address=node,
                        role="dispersal_hub",
                        confidence=min(0.95, 0.5 + (out_degree * 0.04)),
                        evidence={"out_degree": out_degree, "total_out": total_out, "tx_count": tx_count},
                    )
                )
            if in_degree > 5 and total_out < total_in * 0.25:
                roles.append(
                    ProtocolRoleFinding(
                        address=node,
                        role="collector_wallet",
                        confidence=min(0.92, 0.45 + (in_degree * 0.04)),
                        evidence={"in_degree": in_degree, "total_in": total_in, "total_out": total_out},
                    )
                )
        # One role per wallet. A wallet can clear two structural tests at once
        # (a hub that also collects), and the graph already collapses them to
        # one; listing both in the report printed the same address twice with
        # two different labels and two different sets of evidence, which reads
        # as a contradiction rather than as two readings of one wallet. The
        # highest-confidence role is the one the graph shows, so the list keeps
        # that one and drops the other.
        best_by_address: dict[str, ProtocolRoleFinding] = {}
        for role in roles:
            key = role.address.lower()
            current = best_by_address.get(key)
            if current is None or role.confidence > current.confidence:
                best_by_address[key] = role
        return sorted(best_by_address.values(), key=lambda item: item.confidence, reverse=True)[:20]

    def annotate_graph(
        self,
        graph: nx.DiGraph,
        roles: list[ProtocolRoleFinding],
        anomalies: list[AnomalyFinding],
    ) -> None:
        role_by_address = {role.address: role for role in roles}
        anomaly_nodes = {finding.node for finding in anomalies if finding.node}
        anomaly_path_nodes = {address for finding in anomalies for address in finding.path}
        for node in graph.nodes:
            tags: list[str] = []
            risk_score = 0.0
            role = role_by_address.get(node)
            if role:
                tags.append(role.role)
                risk_score = max(risk_score, role.confidence)
            if node in anomaly_nodes or node in anomaly_path_nodes:
                tags.append("anomaly_path")
                risk_score = max(risk_score, 0.85)
            graph.nodes[node]["role"] = role.role if role else None
            graph.nodes[node]["tags"] = sorted(set(tags))
            graph.nodes[node]["risk_score"] = round(min(1.0, risk_score), 4)

    # -- recommended actions ------------------------------------------------
    # Actions are written from what the case actually holds. A fixed list tells
    # an investigator to escalate findings that were never raised and to check
    # touchpoints that do not exist, which reads as boilerplate on a thin case
    # and, worse, implies work the case does not support.
    def _incident_actions(
        self,
        *,
        anomalies: list[AnomalyFinding],
        exchange_roles: list[ProtocolRoleFinding],
        bridge_roles: list[ProtocolRoleFinding],
        ranked_candidates: list[RankedDispersalCandidate],
        events: list[DecodedTransferEvent],
        coverage: Any | None = None,
        ranking_available: bool = True,
        model_installed: bool = True,
    ) -> list[str]:
        if not events:
            return [
                "No transfer was decoded for this window: check the address, the block range and the token filter before reporting anything.",
            ]
        high = [finding for finding in anomalies if finding.severity == "high"]
        medium = [finding for finding in anomalies if finding.severity == "medium"]
        actions: list[str] = []
        if high:
            actions.append(
                f"Prioritise the {count(len(high), 'high-severity path')} for exchange or bridge notification."
            )
        elif medium:
            actions.append(
                f"No high-severity finding fired. Review the {count(len(medium), 'medium-severity finding')} before treating this window as clean."
            )
        elif anomalies:
            actions.append(
                f"Only {count(len(anomalies), 'low-severity finding')} fired. Widen the block range before treating this wallet as low risk."
            )
        else:
            actions.append(
                "No rule finding fired on this window. That is not evidence of ordinary behaviour: widen the block range before drawing a conclusion."
            )
        gap = self._coverage_gap(coverage)
        if exchange_roles and gap:
            # A freeze request is the one action here that leaves the tool and
            # reaches a third party, so it cannot be written with the same
            # confidence on a trace that stopped short of the wallets behind it.
            actions.append(
                f"{count(len(exchange_roles), 'exchange candidate wallet')} "
                f"{agree(len(exchange_roles), 'receives or sends', 'receive or send')} the suspicious chain, but the trace is "
                f"partial: {gap}. Re-run on the exact wallets before drafting a freeze request, and treat any draft as a "
                "starting point rather than a filing."
            )
        elif exchange_roles:
            actions.append(
                f"Escalate the {count(len(exchange_roles), 'exchange candidate wallet')} that "
                f"{agree(len(exchange_roles), 'receives or sends', 'receive or send')} the suspicious chain, and draft the freeze request from that touchpoint."
            )
        else:
            actions.append(
                # The fact is stated once, in the freeze block above the actions,
                # in the wording that reads better. Saying it again here made the
                # same paragraph appear twice on one screen. The action keeps only
                # what an action can carry: what the letter needs.
                # The condition has to be visible before the promise: this line
                # used to sit above the sentence saying no touchpoint was found,
                # and read as a promise the next line withdrew.
                "Where a touchpoint was confirmed above, the case carries the freeze letter with the report."
            )
        if bridge_roles:
            actions.append(
                f"Inspect the {count(len(bridge_roles), 'bridge candidate wallet')} for a cross-chain exit."
            )
        if ranked_candidates:
            # The list this counts is value order, and calling it a ranking sent
            # a reader to the largest transfer instead of the highest-risk
            # wallet: on the documented case those are different addresses. The
            # pointer goes to the risk ranking, which is a different list.
            top_up_count = sum(1 for candidate in ranked_candidates if candidate.top_up)
            top_up_str = ""
            if top_up_count:
                # What the added rows are is on each row: some passed the value
                # on and some are holding it. A sentence above the list that
                # picked one of those answers contradicted the rows underneath.
                top_up_str = (
                    f" {top_up_count} of them were added because too few wallets were flagged in this window. "
                    "They are not findings: each one says on the row whether the wallet passed the value on "
                    "or is holding it."
                )
            # Where to start reading is only a ranking when one was produced. On
            # a chain the model does not rank, the pointer goes to what the case
            # does carry rather than to a list the reader will not find.
            if ranking_available:
                pointer = RANKING_POINTER
            elif model_installed:
                pointer = NO_RANKING_ON_CHAIN_POINTER
            else:
                pointer = MODEL_NOT_INSTALLED_POINTER
            actions.append(
                f"{count(len(ranked_candidates), 'dispersal candidate')} "
                # The list used to be in "value order", which was each wallet's
                # inflow plus outflow summed across every asset - a sum of unlike
                # units, printed under a heading that read as money. The order is
                # now hops from the traced wallet, then how many assets the wallet
                # moved, and the sentence says which.
                f"{agree(len(ranked_candidates), 'is', 'are')} listed nearest first, by hops from the traced "
                f"wallet and then by how many assets each wallet moved, so nothing here adds different assets "
                f"together."
                f"{top_up_str} {pointer}"
            )
        actions.append("Export the report payload before widening the block range.")
        actions.append(
            "Increase max depth only after confirming the root address and the initial dispersal path."
        )
        return actions

    @staticmethod
    def _coverage_gap(coverage: Any | None) -> str:
        """What the fetch did not reach, in words, or "" when it reached everything.

        The report's confidence has to match the trace behind it. Both gaps are
        named with their numbers so the reader can judge the claim rather than
        take it: wallets that were seen and never fetched, and wallets whose
        transfer list was cut before it ended.
        """

        if coverage is None:
            return ""
        discovered = int(getattr(coverage, "wallets_discovered", 0) or 0)
        not_queried = int(getattr(coverage, "wallets_not_queried", 0) or 0)
        truncated = list(getattr(coverage, "truncated", []) or [])
        parts: list[str] = []
        if not_queried:
            parts.append(
                f"{not_queried:,} of {count(discovered, 'wallet')} were seen but never fetched"
                if discovered
                else f"{count(not_queried, 'wallet')} were seen but never fetched"
            )
        if truncated:
            parts.append(
                f"{count(len(truncated), 'wallet')} {agree(len(truncated), 'had its', 'had their')} transfer list cut short"
            )
        return "; ".join(parts)

    def _defi_actions(
        self,
        *,
        defi_roles: list[ProtocolRoleFinding],
        exchange_roles: list[ProtocolRoleFinding],
        bridge_roles: list[ProtocolRoleFinding],
        anomalies: list[AnomalyFinding],
        events: list[DecodedTransferEvent],
    ) -> list[str]:
        if not events:
            return [
                "No transfer was decoded for this window: check the address, the block range and the token filter before auditing anything.",
            ]
        pools = [role for role in defi_roles if role.role == "liquidity_pool_candidate"]
        routers = [role for role in defi_roles if role.role == "swap_router_candidate"]
        actions: list[str] = []
        if pools:
            actions.append(
                f"Review the {count(len(pools), 'liquidity pool candidate')} for abnormal reserve movement."
            )
        if routers:
            actions.append(
                f"Compare the {count(len(routers), 'router candidate')} against known protocol deployments before sign-off."
            )
        if not pools and not routers:
            actions.append(
                "No router or pool candidate met the structural test in this window. Widen the range before concluding the protocol behaved normally."
            )
        if exchange_roles:
            actions.append(
                f"Check the {count(len(exchange_roles), 'exchange candidate wallet')} for custodial entry or exit points."
            )
        if bridge_roles:
            actions.append(
                f"Escalate the {count(len(bridge_roles), 'bridge candidate wallet')} for cross-chain validation."
            )
        if anomalies:
            actions.append(
                f"Inspect the {count(len(anomalies), 'anomaly finding')} that "
                f"{agree(len(anomalies), 'overlaps', 'overlap')} protocol candidates."
            )
        else:
            actions.append(
                "No anomaly finding overlapped a protocol candidate in this window."
            )
        return actions

    def _compliance_actions(
        self,
        *,
        anomalies: list[AnomalyFinding],
        exchange_roles: list[ProtocolRoleFinding],
        bridge_roles: list[ProtocolRoleFinding],
        events: list[DecodedTransferEvent],
    ) -> list[str]:
        if not events:
            return [
                "No transfer was decoded for this window: check the address, the block range and the token filter before filing anything.",
            ]
        actions = [
            "Attach the exported JSON report to the case file with the RPC provider and block range.",
            "Preserve transaction hashes and graph payload as reproducible evidence references.",
        ]
        if anomalies:
            actions.append(
                f"Review the {count(len(anomalies), 'heuristic finding')} before relying on the report for a regulatory submission."
            )
        else:
            actions.append(
                "No heuristic finding fired on this window; record that the evidence set is transfer records only."
            )
        if exchange_roles:
            actions.append(
                f"Flag the {count(len(exchange_roles), 'exchange candidate wallet')} as "
                f"{agree(len(exchange_roles), 'a compliance touchpoint', 'compliance touchpoints')} in the case notes."
            )
        if bridge_roles:
            actions.append(
                f"Flag the {count(len(bridge_roles), 'bridge candidate wallet')} as "
                f"{agree(len(bridge_roles), 'a cross-chain compliance touchpoint', 'cross-chain compliance touchpoints')}."
            )
        return actions

    def _defi_audit_report(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        anomalies: list[AnomalyFinding],
        roles: list[ProtocolRoleFinding],
        *,
        exchange_addresses: frozenset[str] = frozenset(),
    ) -> UseCaseReport:
        defi_roles = [role for role in roles if role.role in {"swap_router_candidate", "liquidity_pool_candidate"}]
        exchange_roles = [role for role in roles if role.role == "exchange_candidate"]
        token_counter = Counter(event.token_symbol for event in events)
        narrative = self._reconstruction_narrative(graph, events, anomalies, "contract behavior around router and pool activity")
        highlights = [
            f"{len(defi_roles)} protocol role candidates detected across {len(token_counter)} token symbols.",
            f"{graph.number_of_edges()} directed transfer links compiled for router/pool flow review.",
            narrative,
        ]
        native_line = self._native_case_line(events)
        if native_line:
            highlights.insert(0, native_line)
        if exchange_roles:
            highlights.append(self._exchange_tag_line(exchange_roles, exchange_addresses))
        bridge_roles = [role for role in roles if role.role == "bridge_candidate"]
        if bridge_roles:
            highlights.append(f"{len(bridge_roles)} bridge candidate touchpoints detected for cross-chain review.")
        if anomalies:
            highlights.append(f"{len(anomalies)} findings overlap the transfer graph.")
        return UseCaseReport(
            profile="defi_audit",
            title="DeFi Protocol Auditing",
            summary="Trace fund flows through complex swap routers and liquidity pools to explain contract behavior, not just wallet movement.",
            key_metrics={
                "protocol_candidate_count": len(defi_roles),
                "token_symbol_count": len(token_counter),
                "transfer_count": len(events),
                "graph_density": round(nx.density(graph), 6) if graph.number_of_nodes() > 1 else 0.0,
            },
            highlights=highlights,
            recommended_actions=self._defi_actions(
                defi_roles=defi_roles,
                exchange_roles=exchange_roles,
                bridge_roles=bridge_roles,
                anomalies=anomalies,
                events=events,
            ),
            protocol_roles=defi_roles + exchange_roles + bridge_roles,
        )

    def _incident_response_report(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        anomalies: list[AnomalyFinding],
        roles: list[ProtocolRoleFinding],
        *,
        root_target: str | None = None,
        partial_wallets: frozenset[str] = frozenset(),
        coverage: Any | None = None,
        ranking_available: bool = True,
        model_installed: bool = True,
        exchange_addresses: frozenset[str] = frozenset(),
        profile_chosen: bool = True,
    ) -> UseCaseReport:
        dispersal_roles = [role for role in roles if role.role in {"dispersal_hub", "collector_wallet"}]
        exchange_roles = [role for role in roles if role.role == "exchange_candidate"]
        bridge_roles = [role for role in roles if role.role == "bridge_candidate"]
        ranked_candidates = self._rank_dispersal_candidates(
            graph, events, roles, anomalies, root_target=root_target, partial_wallets=partial_wallets
        )
        candidate_count = len(ranked_candidates) if ranked_candidates else len(dispersal_roles)
        blocks = [event.block_number for event in events]
        unique_recipients = {address_key(event.to_address) for event in events}
        high_findings = [finding for finding in anomalies if finding.severity == "high"]
        narrative = self._reconstruction_narrative(graph, events, anomalies, "exploit dispersal from the traced wallet")
        qualifier = window_qualifier(coverage, blocks)
        highlights = [
            f"{len(unique_recipients)} unique recipient address{'es' if len(unique_recipients) != 1 else ''} observed"
            f"{' ' + qualifier if qualifier else ''}.",
            f"{len(high_findings)} high-severity findings identified for escalation.",
            narrative,
        ]
        native_line = self._native_case_line(events)
        if native_line:
            highlights.insert(0, native_line)
        if blocks:
            first_block, last_block = min(blocks), max(blocks)
            highlights.append(
                # A reader who asked for a range and is told "confined to block
                # 16905894" cannot see that this sentence describes the transfers
                # that were read, not the window that was requested.
                f"Every transfer read in this case sits in block {first_block}; the requested window is printed "
                "in the header."
                if first_block == last_block
                else f"The transfers read in this case span blocks {first_block} through {last_block}; the requested "
                "window is printed in the header."
            )
        if exchange_roles:
            highlights.append(self._exchange_tag_line(exchange_roles, exchange_addresses))
        if bridge_roles:
            highlights.append(f"{len(bridge_roles)} bridge candidate wallets detected in the response path.")
        # A run that never picked a profile is a wallet trace, not an incident
        # response: the same content, named for what the reader actually asked
        # for. The profile's own title is kept for when it is chosen.
        if profile_chosen:
            title = "Incident Response"
            summary = (
                "Rapidly reconstruct exploit dispersal post-incident so investigators can map the fraudulent "
                "wallet, follow the money, and act faster."
            )
        else:
            title = "Wallet trace"
            summary = (
                "What this wallet sent and received in the blocks read, the wallets it reached, the rules that "
                "fired, and what the trace does not prove."
            )
        return UseCaseReport(
            profile="incident_response",
            title=title,
            summary=summary,
            key_metrics={
                "recipient_count": len(unique_recipients),
                "high_severity_findings": len(high_findings),
                "dispersal_candidate_count": candidate_count,
                "first_block": min(blocks) if blocks else None,
                "last_block": max(blocks) if blocks else None,
                # Only on a case that has them: a token case's metrics are what
                # they were, down to the keys.
                **(
                    {"native_transfer_count": sum(1 for event in events if event.asset_standard == "NATIVE")}
                    if native_only(events)
                    else {}
                ),
            },
            highlights=highlights,
            recommended_actions=self._incident_actions(
                anomalies=anomalies,
                exchange_roles=exchange_roles,
                bridge_roles=bridge_roles,
                ranked_candidates=ranked_candidates,
                events=events,
                coverage=coverage,
                ranking_available=ranking_available,
                model_installed=model_installed,
            ),
            protocol_roles=dispersal_roles + exchange_roles + bridge_roles,
            ranked_dispersal_candidates=ranked_candidates,
            report_version="1.1.0",
        )

    def _compliance_report(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        anomalies: list[AnomalyFinding],
        roles: list[ProtocolRoleFinding],
        *,
        exchange_addresses: frozenset[str] = frozenset(),
    ) -> UseCaseReport:
        total_value = sum(event.amount for event in events)
        token_counter = Counter(event.token_symbol for event in events)
        tx_hashes = {event.tx_hash for event in events}
        exchange_roles = [role for role in roles if role.role == "exchange_candidate"]
        bridge_roles = [role for role in roles if role.role == "bridge_candidate"]
        narrative = self._reconstruction_narrative(graph, events, anomalies, "evidence trail for compliance review")
        decoded_label = "native value movements" if native_only(events) else "decoded ERC-20 transfer events"
        highlights = [
            f"{len(events)} {decoded_label} retained in the evidence set.",
            f"{len(tx_hashes)} unique transactions represented in the visual report.",
            f"{len(anomalies)} heuristic findings included for audit review.",
            narrative,
        ]
        native_line = self._native_case_line(events)
        if native_line:
            highlights.insert(0, native_line)
        if exchange_roles:
            highlights.append(self._exchange_tag_line(exchange_roles, exchange_addresses))
        if bridge_roles:
            highlights.append(f"{len(bridge_roles)} bridge candidate wallets were flagged in the evidence set.")
        return UseCaseReport(
            profile="compliance_reporting",
            title="Compliance Reporting",
            summary="Generate transparent, visual evidence reports that reconstruct what happened and preserve the transaction trail for review.",
            key_metrics={
                "decoded_transfer_count": len(events),
                "unique_transaction_count": len(tx_hashes),
                "unique_token_count": len(token_counter),
                # No aggregate value: a sum of raw units across assets is not a
                # figure anybody can read, and nothing prints it.
                "graph_node_count": graph.number_of_nodes(),
                "graph_link_count": graph.number_of_edges(),
            },
            highlights=highlights,
            recommended_actions=self._compliance_actions(
                anomalies=anomalies,
                exchange_roles=exchange_roles,
                bridge_roles=bridge_roles,
                events=events,
            ),
            protocol_roles=roles,
        )

    def _reconstruction_narrative(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        anomalies: list[AnomalyFinding],
        focus: str,
    ) -> str:
        if not events:
            return f"No transfer trail was retained for {focus}."

        first_block = min(event.block_number for event in events)
        last_block = max(event.block_number for event in events)
        # "blocks X to Y" rather than "from block X to Y": the focus phrase ends
        # in a place ("from the traced wallet"), so a second "from" read as a
        # stutter once the profile copy changed - "dispersal from the traced
        # wallet from block 16818032 to 16818102".
        window = (
            f"within block {first_block}"
            if first_block == last_block
            else f"blocks {first_block} to {last_block}"
        )
        # The anchor used to be the alphabetically first node any finding named,
        # which picked an address for its spelling and then said "the surrounding
        # anomaly path" without saying what that was. The anchor is now the wallet
        # the findings actually concentrate on, and the sentence gives the count.
        node_counts = Counter(finding.node for finding in anomalies if finding.node)
        if node_counts:
            primary, named = sorted(node_counts.items(), key=lambda item: (-item[1], item[0]))[0]
            total = len(anomalies)
            # The sentence used to claim the trace started at the wallet a finding
            # names. It does not: the trace starts at the address the complainant
            # gave, and a finding names a wallet the trace reached. On the
            # documented case the old wording put 0xa3e8Af at the head of a trail
            # that begins at the root and ends there. The sentence now says only
            # what is true, which is which wallet the findings name.
            if named == total and len(node_counts) == 1:
                if total == 1:
                    return f"Reconstructed {focus}, {window}. The one finding names {primary}."
                return (
                    f"Reconstructed {focus}, {window}. All {count(total, 'finding')} "
                    f"name {primary}."
                )
            if named > 1:
                return (
                    f"Reconstructed {focus}, {window}. {named} of the {total} findings "
                    f"name {primary}."
                )
            return (
                f"Reconstructed {focus}, {window}. The one wallet a finding names is {primary}."
            )
        root = max(
            graph.nodes,
            key=lambda node: float(graph.nodes[node].get("risk_score", 0.0)) if node in graph else 0.0,
            default=None,
        )
        if root:
            return f"Reconstructed {focus}, {window}, around {root}."
        return f"Reconstructed {focus}, {window}."

    def _rank_dispersal_candidates(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        roles: list[ProtocolRoleFinding],
        anomalies: list[AnomalyFinding],
        *,
        root_target: str | None = None,
        partial_wallets: frozenset[str] = frozenset(),
    ) -> list[RankedDispersalCandidate]:
        if not events or not graph.nodes:
            return []

        exchange_addresses = {r.address.lower() for r in roles if r.role in {"exchange_candidate", "bridge_candidate"}}
        wallet_nodes = [n for n, data in graph.nodes(data=True) if data.get("kind") != "transaction"]

        if not wallet_nodes:
            return []

        # The root is the address the caller asked about, not the sender of the
        # first decoded event. When the traced wallet is the recipient of the
        # first transfer, which is the ordinary shape of a scam case, the two
        # differ: that sender is the counterparty, and ranking from it put the
        # traced wallet in its own dispersal list and measured every hop from
        # the wrong node.
        # One entry per wallet. The pool used to hold raw node names, so a wallet
        # that appeared once checksummed and once lowercase produced two rows with
        # the same value and hops, and the candidate count said three where there
        # were two. Keys are address_key(); the node name is what a row displays.
        node_for = {address_key(w): w for w in wallet_nodes}

        root_address = address_key(root_target or events[0].from_address)
        root_node_in_graph = node_for.get(root_address)
        if root_node_in_graph is None:
            root_node_in_graph = wallet_nodes[0]
            root_address = address_key(root_node_in_graph)

        undirected_g = graph.to_undirected()
        hop_distances: dict[str, int] = {}

        for w in wallet_nodes:
            w_lower = address_key(w)
            try:
                if root_node_in_graph in undirected_g and w in undirected_g:
                    dist = nx.shortest_path_length(undirected_g, source=root_node_in_graph, target=w)
                    hop_distances[w_lower] = max(1, int(dist))
                else:
                    hop_distances[w_lower] = 2
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                hop_distances[w_lower] = 3

        wallet_values: dict[str, float] = {}
        for w in wallet_nodes:
            data = graph.nodes[w]
            val = float(data.get("total_in", 0.0)) + float(data.get("total_out", 0.0))
            wallet_values[address_key(w)] = val

        max_val = max(wallet_values.values()) if wallet_values and max(wallet_values.values()) > 0 else 1.0

        candidate_pool: set[str] = set()
        for r in roles:
            candidate_pool.add(address_key(r.address))
        for a in anomalies:
            if a.node:
                candidate_pool.add(address_key(a.node))
            for p in a.path:
                candidate_pool.add(address_key(p))

        # Filter before counting. The old order counted whatever the findings
        # carried, then dropped anything that was not a wallet, so a finding
        # holding transaction hashes could make a pool of three real addresses
        # look full and switch the top-up off.
        candidate_pool = {key for key in candidate_pool if key != root_address and key in node_for}

        # Top-up, and only with wallets that moved value in this window. A node
        # that received and sent nothing is not a place the money went, and
        # filling the list with the largest of those presented a dead end as a
        # dispersal: the row claimed an amount was routed in N hops by a wallet
        # that routed nothing. Rows added here also say whether the wallet
        # passed the value on or is holding it, because those are two different
        # answers to "where did it go".
        top_up: set[str] = set()
        if len(candidate_pool) < 5:
            placeable = [
                key
                for key in node_for
                if key != root_address
                and key not in candidate_pool
                and wallet_values.get(key, 0.0) > 0
            ]
            placeable.sort(key=lambda key: wallet_values.get(key, 0.0), reverse=True)
            for w in placeable:
                if len(candidate_pool) + len(top_up) >= 5:
                    break
                top_up.add(w)
            candidate_pool |= top_up

        # What each wallet moved, counted rather than summed: a case file can
        # print these without a price source, which is why they replace the
        # cross-asset total that used to head that column.
        assets_by_wallet: dict[str, set[str]] = defaultdict(set)
        transfers_by_wallet: dict[str, int] = defaultdict(int)
        for event in events:
            for endpoint in (event.from_address, event.to_address):
                endpoint_key = address_key(endpoint)
                assets_by_wallet[endpoint_key].add(address_key(event.contract_address))
                transfers_by_wallet[endpoint_key] += 1

        scored_candidates = []
        for key in candidate_pool:
            w = node_for[key]
            w_lower = key
            val = wallet_values.get(w_lower, 0.0)
            val_score = min(1.0, val / max_val) if max_val > 0 else 0.0
            hops = hop_distances.get(w_lower, 2)
            hop_score = max(0.1, 1.0 - 0.25 * (hops - 1))
            is_ex = w_lower in exchange_addresses

            ex_bonus = 0.35 if is_ex else 0.0
            composite_score = round(min(0.99, (val_score * 0.4) + (hop_score * 0.35) + ex_bonus), 2)

            # The number on the card is this wallet's inflow plus its outflow in
            # the window, so the line says received and sent rather than
            # "routed": one word covered both directions and overstated what a
            # wallet that kept most of what arrived actually passed on.
            total_in = float(graph.nodes[w].get("total_in", 0.0))
            total_out = float(graph.nodes[w].get("total_out", 0.0))
            # The totals on the node are sums of transfer units across assets. The
            # row says what the wallet actually received and sent, asset by asset,
            # because one unit printed beside a mixed total is a false label.
            movement = _wallet_movement(events, w)
            hop_str = f"{hops} hop{'s' if hops > 1 else ''}"
            ex_str = "; flagged as Exchange/Bridge Touchpoint" if is_ex else ""
            if w in top_up:
                if total_out > 0:
                    why = (
                        "No rule flagged this wallet: it is listed because the case had too few flagged "
                        "wallets to show where the value went."
                    )
                else:
                    why = (
                        "It received this from the traced wallet and sent nothing on in this window, so it is "
                        "a holding place rather than a hand-off; no rule flagged it."
                    )
                justification_detail = f"{movement} in {hop_str}{ex_str}. {why}"

            else:
                # The flag ends the sentence here, so it carries the full stop.
                # Without it the row ran on into whatever the report appended
                # next, and read as two half-sentences rather than one fact.
                justification_detail = f"{movement} in {hop_str}{ex_str}."

            is_partial = w_lower in partial_wallets
            scored_candidates.append({
                "address": w,
                "score": composite_score,
                "total_value": val,
                "asset_count": len(assets_by_wallet.get(w_lower, ())),
                "transfer_count": transfers_by_wallet.get(w_lower, 0),
                "hops": hops,
                "is_exchange": is_ex,
                "justification_detail": justification_detail,
                "partial": is_partial,
                "partial_note": PARTIAL_NOTE if is_partial else None,
                "top_up": w in top_up,
            })

        # Nearest and broadest first, not "by value": a sum of unlike units is
        # not an order, and the column that printed it read as dollars. The
        # composite score stays in the payload for anything that reads it, but
        # the list a person sees is the structural one - how far the wallet is
        # from the traced one, then how much of the case it touched.
        scored_candidates.sort(
            key=lambda x: (x["hops"], -x["asset_count"], -x["transfer_count"], x["address"].lower())
        )

        results: list[RankedDispersalCandidate] = []
        for idx, c in enumerate(scored_candidates[:15], start=1):
            rank_justification = c["justification_detail"]
            results.append(
                RankedDispersalCandidate(
                    address=c["address"],
                    rank=idx,
                    score=c["score"],
                    total_value=c["total_value"],
                    asset_count=c["asset_count"],
                    transfer_count=c["transfer_count"],
                    hops=c["hops"],
                    is_exchange=c["is_exchange"],
                    justification=rank_justification,
                    partial=c["partial"],
                    partial_note=c["partial_note"],
                    top_up=c["top_up"],
                )
            )

        return results


def _mixed_asset_line(events: list[DecodedTransferEvent]) -> str | None:
    """One sentence naming every asset in a case that carries more than one."""

    names: list[str] = []
    native = sorted({str(event.token_symbol or "") for event in events
                     if str(getattr(event, "asset_standard", "") or "").upper() == "NATIVE"
                     and event.token_symbol})
    names.extend(native)
    seen: set[str] = set()
    for event in events:
        if str(getattr(event, "asset_standard", "") or "").upper() not in {"ERC20", "TRC20"}:
            continue
        contract = str(event.contract_address or "")
        key = contract.lower()
        if not key or key in seen:
            continue
        seen.add(key)
        symbol = str(event.token_symbol or "")
        if symbol and not symbol.startswith("TKN-"):
            names.append(symbol)
        elif len(contract) >= 42:
            names.append(f"the token at {contract[:6]}\u2026{contract[-6:]}")
        else:
            names.append("an unnamed token")
    if len(names) < 2:
        return None
    listed = ", ".join(names[:-1]) + " and " + names[-1]
    return (
        f"This case carries more than one asset: {listed}. Each transfer is drawn at its own asset's amount, "
        "so no single unit applies to the canvas."
    )


def graph_dust_note(
    dust_count: int, unit_name: str | None = None, largest: float | None = None
) -> str | None:
    """The sentence that reconciles the graph with the trail's dust rule.

    The trail leaves dust out and the graph does not, so a reader comparing the
    two was comparing different data with nothing saying so. The sentence says
    what the trail skipped and where the line fell, and that the skipped value is
    still in the case's totals rather than deleted.

    It used to say "This view draws every transfer that was read". That was false:
    the view draws the transfers that touch the wallets it shows, and on the
    documented TRON case the two transfers the trail called dust were not on it.
    A sentence reconciling two numbers cannot itself be wrong about either.
    """

    count = int(dust_count or 0)
    if count <= 0:
        return None
    noun = "transfer" if count == 1 else "transfers"
    pronoun = "it" if count == 1 else "them"
    unit = f" in {unit_name}" if unit_name else ""
    line = f"The trail treated {count} {noun}{unit} as dust and did not follow {pronoun}"
    if unit_name and largest:
        line += f", the largest {_dust_amount(largest)} {unit_name}"
    stay = "It stays" if count == 1 else "They stay"
    return (
        f"{line}. {stay} in the case's totals rather than being deleted; the graph draws the transfers "
        "that touch the wallets it shows, so a dust transfer may not be on it."
    )


def _dust_amount(value: float) -> str:
    """A dust amount without trailing zeros, in the unit already named beside it."""

    text = f"{float(value):,.6f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text
