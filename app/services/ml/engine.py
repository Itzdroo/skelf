"""ML risk layer: score the wallets a case already traced.

Inputs are the structures the rule engine produced for this case - the decoded
events, the NetworkX graph and the heuristic findings. Nothing here fetches
chain data or re-derives a rule: the model's job is to rank wallets for the
investigator, and every score ships with the features that produced it.
"""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

import networkx as nx

from app.core.addressing import codec_for_family
from app.core.chains import get_chain_config

# Chains the model produces a ranking on. The artifact was fitted on Ethereum
# wallet behaviour; scored on unchanged rows it inverts on TRON, so no ranking is
# made there. Anything that points a reader at a ranking asks this rather than
# repeating the chain name, so the report and the model cannot drift apart.
RANKING_CHAINS = frozenset({"ethereum"})


def ranking_supported(chain: str) -> bool:
    """Whether a case on this chain gets a ranking at all."""

    return chain in RANKING_CHAINS
from app.core.config import APP_DIR
from app.models.schemas import (
    AnomalyFinding,
    DecodedTransferEvent,
    ExitHop,
    MlRecipient,
    NativeStructuralRank,
    MlRiskAssessment,
    MlRiskDriver,
    MlWalletRisk,
)
from app.services.heuristics import PARTIAL_NOTE
from app.services.ml.exit_hop import resolve_exit_hop
from app.services.ml.features import build_profiles
from app.services.ml.model import Driver, RiskModel
from app.services.wallet_history import HISTORY_PAGE_CAP
from app.services.plain_text import agree, count, plural


MODEL_PATH = APP_DIR / "data" / "ml" / "risk_model.json"
MAX_DRIVERS = 3
# How many fallback wallets the note names before it starts counting the rest:
# enough to act on, short enough to read in a paragraph.
MAX_NAMED_FALLBACKS = 5
MAX_RANKED = 25
# Below this many transfers the score is a ratio over a handful of rows, so a
# single transfer listed by one provider and not another moves it: measured on
# the frozen set, every wallet that moved by more than 0.2 when the same rows
# were re-read had 20 transfers or fewer, and 13 of the 19 had five or fewer.
# The score is still shown; the row says what it rests on.
THIN_EVIDENCE_TRANSFERS = 20
# The recipient list is shown, not read in full: a depth-1 case on a busy chain
# can have thousands of single-receipt wallets, and every one of them would
# otherwise be serialised into the response and rendered into the panel. A
# five-thousand-wallet case was a 1.2 MB response before this cap.
MAX_RECIPIENTS = 25


class MlRiskEngine:
    def __init__(self, model: RiskModel | None = None, model_path: Path | None = MODEL_PATH) -> None:
        if model is not None:
            self.model = model
        elif model_path is not None and Path(model_path).exists():
            self.model = RiskModel.load(model_path)
        else:
            self.model = None

    @property
    def available(self) -> bool:
        return self.model is not None

    def assess(
        self,
        graph: nx.DiGraph,
        events: list[DecodedTransferEvent],
        findings: list[AnomalyFinding],
        *,
        target: str,
        profile: str = "incident_response",
        history_provider=None,
        widen_limit: int = MAX_RANKED,
        exchange_addresses: frozenset[str] = frozenset(),
        protocol_addresses: frozenset[str] = frozenset(),
        narrow_block_window: int = 2,
        chain: str = "ethereum",
        partial_addresses: frozenset[str] = frozenset(),
    ) -> MlRiskAssessment | None:
        if self.model is None:
            return None

        codec = codec_for_family(get_chain_config(chain).family)
        exit_hop = resolve_exit_hop(
            events,
            target=target,
            exchange_addresses=exchange_addresses,
            protocol_addresses=protocol_addresses,
            burn_addresses=codec.burn_addresses,
        )
        if not ranking_supported(chain):
            # The model was fitted on Ethereum wallet behaviour and it does not
            # transfer. Scored on unchanged rows it ranks sanctioned TRON
            # wallets below ordinary ones (ROC AUC 0.345, and 0.462 inside the
            # activity stratum where both classes are equally busy), which is
            # worse than chance. A score here reads as a ranking and is not one,
            # so none is produced and the note says why: the rules and the graph
            # are the evidence on this chain, and an investigator is better
            # served by no number than by a misleading one.
            return MlRiskAssessment(
                chain=chain,
                model_name=self.model.name,
                model_version=self.model.version,
                trained_on=self.model.trained_on,
                feature_schema_version=self.model.feature_schema_version,
                decision_threshold=self.model.decision_threshold,
                exit_hop=exit_hop,
                ranking=[],
                recipients=[],
                recipients_total=0,
                wallets_scored=0,
                provisional=self.model.provisional,
                note=(
                    f"No wallet is ranked on {chain.upper()}. The model was fitted on Ethereum wallet "
                    f"behaviour and it does not transfer to this chain: measured on unchanged rows it "
                    f"ranks sanctioned {chain.upper()} wallets below ordinary ones, which is worse than "
                    "chance, and at equal activity it still inverts. Showing a score here would read as "
                    "a ranking and it is not one. The rule findings, the graph and the exit hop above "
                    "are the evidence on this case."
                ),
            )
        native_only = bool(events) and all(event.asset_standard == "NATIVE" for event in events)
        if native_only:
            order = structural_order(
                events,
                target=target,
                graph=graph,
                exchange_addresses=exchange_addresses,
                protocol_addresses=protocol_addresses,
                partial_addresses=partial_addresses,
            )
            # The artifact was fitted on token-transfer behaviour, and the case
            # window here is the chain's own coin. Measured on the Euler exploit
            # on 30 December 2026 - six native rows, four wallets scored - it put
            # WETH and the Lido stETH pool in the high band at 0.99999 and 0.987
            # while the wallet the 88,752 ETH was paid to scored 0.443, low. That
            # is the pools the funds came from ranked above the wallet they went
            # to, on the only case anyone would look at first. No number is worth
            # that: the exit hop, the rule findings and the graph are the evidence
            # here, and the note says which of the two the reader has.
            return MlRiskAssessment(
                chain=chain,
                model_name=self.model.name,
                model_version=self.model.version,
                trained_on=self.model.trained_on,
                feature_schema_version=self.model.feature_schema_version,
                decision_threshold=self.model.decision_threshold,
                exit_hop=exit_hop,
                ranking=[],
                structural_order=order,
                recipients=[],
                recipients_total=0,
                wallets_scored=0,
                provisional=self.model.provisional,
                note=_structural_note(exit_hop, order),
            )
        profiles = build_profiles(events, narrow_block_window=narrow_block_window)
        excluded = (
            set(exchange_addresses)
            | set(protocol_addresses)
            | {event.contract_address.lower() for event in events}
            | ({exit_hop.address.lower()} if exit_hop else set())
        )
        if profile == "incident_response":
            # The root is the victim in incident response: reported as the case
            # target, never scored as a suspect. Audit profiles review it.
            excluded.add(target.lower())

        node_lookup = _lowercase_nodes(graph)
        # Incident response walks down from the exit hop; the audit profiles
        # review the whole traced graph, so every wallet is eligible there.
        downstream_only = exit_hop is not None and profile == "incident_response"

        # Which wallets can actually appear in the ranking, with their hop
        # count. Widening costs at least one API call per wallet, so the budget
        # is spent only on these and never on a counterparty nobody will read.
        eligible: list[tuple[str, int | None]] = []
        for address in profiles:
            if address in excluded:
                continue
            hops = _hops_from(graph, node_lookup, exit_hop.address, address) if downstream_only else None
            if downstream_only and hops is None:
                continue
            eligible.append((address, hops))

        widened = 0
        # The event list each widened wallet was actually scored on, so the
        # single-receipt test below reads the merged footprint rather than
        # whether a fetch happened at all: a fetch that returns only the case's
        # own transfers leaves the wallet exactly as bare as it was.
        widened_events: dict[str, list[DecodedTransferEvent]] = {}
        fallbacks = 0
        retried_reads = 0
        # address -> (provider that answered, how the read ended, retries used)
        wallet_reads: dict[str, tuple[str, str, int, str]] = {}
        fallback_addresses: set[str] = set()
        retried_addresses: set[str] = set()
        window_only = False
        if history_provider is not None and eligible:
            if not history_provider.supports(chain):
                # The provider reads one chain's explorer. Scoring a wallet on a
                # different chain's history would be worse than not widening, so
                # the case keeps its own window and the note says so.
                window_only = True
            else:
                for address in _widening_targets(eligible, profiles, self.model, widen_limit):
                    reader = getattr(history_provider, "history_with_source", None)
                    came_from_fallback = False
                    came_from_retry = False
                    # A provider without history_with_source hands back events
                    # only, so the read has no provenance to record. Empty is the
                    # true value there, not a missing one.
                    read_source = ""
                    read_status = ""
                    read_retried = 0
                    read_fallback_from = ""
                    if reader is not None:
                        record = reader(address, chain)
                        extra = record.events
                        came_from_fallback = bool(getattr(record, "fallback_from", ""))
                        # A read that needed a second ask carries the same rows
                        # and a different story. Counting it is what lets the
                        # note below be true rather than reassuring.
                        came_from_retry = bool(int(getattr(record, "retried", 0) or 0))
                        read_source = str(getattr(record, "source", "") or "")
                        read_status = str(getattr(record, "status", "") or "")
                        read_retried = int(getattr(record, "retried", 0) or 0)
                        read_fallback_from = str(getattr(record, "fallback_from", "") or "")
                    else:
                        extra = history_provider.history(address, chain)
                    if not extra:
                        # Unfetchable history leaves the wallet on its case
                        # window rather than dropping it from the ranking.
                        continue
                    case_events = [
                        event
                        for event in events
                        if address in (event.from_address.lower(), event.to_address.lower())
                    ]
                    # The provider returns the wallet's recent transfers, so some
                    # of them are the transfers the case window already holds. A
                    # transfer is identified by its transaction hash and log
                    # index, and an overlap is merged once: counting it twice
                    # inflates the activity features and depresses the score by
                    # however much of the wallet's history the case window covers.
                    merged = list(case_events)
                    seen = {(event.tx_hash, event.log_index) for event in merged}
                    for event in extra:
                        key = (event.tx_hash, event.log_index)
                        if key in seen:
                            continue
                        seen.add(key)
                        merged.append(event)
                    profile_after = build_profiles(
                        merged, narrow_block_window=narrow_block_window
                    ).get(address)
                    if profile_after is not None:
                        profiles[address] = profile_after
                        widened += 1
                        widened_events[address] = merged
                        wallet_reads[address] = (read_source, read_status, read_retried, read_fallback_from)
                        if came_from_fallback:
                            fallbacks += 1
                            fallback_addresses.add(address)
                        # A retry that was refused and then answered by the
                        # fallback provider is a second-source read, not a
                        # second-attempt one: the fallback note already covers
                        # it, and counting it here would credit the retry with
                        # data that came from somewhere else. Seen on the live
                        # page on 20 December, when the primary refused every
                        # read and both notes fired for the same five wallets.
                        if came_from_retry and not came_from_fallback:
                            retried_reads += 1
                            retried_addresses.add(address)

        # A wallet whose whole footprint in this case is one receipt is listed
        # but not scored. Every such wallet has the same vector - one transfer,
        # one counterparty, one token - so every one of them lands on the same
        # score, and that score reads as reassurance: a lone receipt looks like a
        # dormant wallet to a model whose features are all counts. On a chain with
        # no history source to widen from, that is the shape of every depth-1
        # recipient, which is exactly the list an investigator reads.
        window_touch: dict[str, list[DecodedTransferEvent]] = {}
        for event in events:
            window_touch.setdefault(event.from_address.lower(), []).append(event)
            recipient_key = event.to_address.lower()
            if recipient_key != event.from_address.lower():
                window_touch.setdefault(recipient_key, []).append(event)

        recipients: list[MlRecipient] = []
        bare_receipts: set[str] = set()
        for address, hops in eligible:
            touch = widened_events.get(address) or window_touch.get(address) or []
            if len(touch) != 1:
                continue
            only = touch[0]
            if only.to_address.lower() != address or only.from_address.lower() == address:
                continue
            bare_receipts.add(address)
            recipients.append(
                MlRecipient(
                    address=profiles[address].display_address,
                    received_from=only.from_address,
                    amount=only.amount,
                    token_symbol=only.token_symbol,
                    block_number=only.block_number,
                    tx_hash=only.tx_hash,
                    hops_from_exit_hop=hops,
                )
            )
        recipients.sort(key=lambda row: (-row.amount, row.address.lower()))
        recipients_total = len(recipients)
        recipients = recipients[:MAX_RECIPIENTS]

        scored: list[
            tuple[float, str, str, list[Driver], int | None, list[str], str | None, int]
        ] = []
        for address, hops in eligible:
            if address in bare_receipts:
                continue
            profile = profiles[address]
            score, drivers = self.model.score(profile.features)
            scored.append(
                (
                    score,
                    address,
                    profile.display_address,
                    drivers,
                    hops,
                    profile.tx_hashes,
                    (wallet_reads.get(address) or ("", "", 0, ""))[0] or None,
                    profile.event_count,
                )
            )

        # Nothing downstream moved inside the window, so there is no trail to
        # order. The wallets that did receive value are the only candidates the
        # case has, and refusing to score them left a reader with an empty
        # ranking on a case whose thief is often one of them. They are scored,
        # and the note says the order is a tie-break wherever the scores are
        # equal - a row here is a candidate, not a finding.
        scored_from_receipts = False
        if not scored:
            # `eligible` holds only the wallets downstream of the exit hop, and
            # the case that reaches this branch is the one where nothing is
            # downstream. The candidates are every scored wallet the case holds,
            # with the same exclusions the ranking already applies.
            #
            # This used to fire only on incident_response, so any other profile
            # reached the note's "the ranking covers the whole case instead" line
            # with an empty table under it - apecoin's thief was in the graph and
            # was never scored. The sentence and the code have to agree, so the
            # fallback is not gated on a profile any more.
            for address in profiles:
                if address in excluded:
                    continue
                hops = None
                profile_row = profiles[address]
                score, drivers = self.model.score(profile_row.features)
                scored.append(
                    (
                        score,
                        address,
                        profile_row.display_address,
                        drivers,
                        hops,
                        profile_row.tx_hashes,
                        (wallet_reads.get(address) or ("", "", 0, ""))[0] or None,
                        profile_row.event_count,
                    )
                )
            scored_from_receipts = bool(scored)

        scored.sort(key=lambda row: (-row[0], row[1]))
        ranking = [
            MlWalletRisk(
                rank=index,
                address=display_address,
                score=score,
                band=_band(score, self.model),
                hops_from_exit_hop=hops,
                drivers=[
                    MlRiskDriver(
                        feature=driver.feature,
                        label=driver.label,
                        value=round(driver.value, 6),
                        weight=round(driver.weight, 6),
                        contribution=round(driver.contribution, 6),
                        direction="raises" if driver.raises else "lowers",
                    )
                    for driver in drivers[:MAX_DRIVERS]
                ],
                evidence_tx_hashes=tx_hashes[:5],
                history_source=history_source,
                history_fallback_from=(
                    (wallet_reads.get(address) or ("", "", 0, ""))[3] or None
                ),
                transfers_used=transfers_used,
                evidence_note=_thin_evidence_note(transfers_used),
                explanation=_explain(drivers),
                # All six, in feature order, so the row's own arithmetic can be
                # checked: intercept plus every contribution is the log-odds the
                # score came from. The row still shows three; the artefact keeps
                # the six.
                contributions=[
                    MlRiskDriver(
                        feature=driver.feature,
                        label=driver.label,
                        value=round(driver.value, 6),
                        weight=round(driver.weight, 6),
                        contribution=round(driver.contribution, 6),
                        direction="raises" if driver.raises else "lowers",
                    )
                    for driver in self.model.weighted_contributions(profiles[address].features)
                ],
                intercept=round(float(self.model.intercept), 6),
            )
            for index, (
                score,
                address,
                display_address,
                drivers,
                hops,
                tx_hashes,
                history_source,
                transfers_used,
            ) in enumerate(scored[:MAX_RANKED], start=1)
        ]

        # A rank is a claim that one wallet is more suspicious than the next.
        # Where the scores are identical the order is alphabetical, so the note
        # says so rather than letting the numbering imply a judgement.
        # How many wallets are actually in a tie, and in how many groups. Counting
        # the rows beyond the first of each group understates it: a pair would be
        # reported as one wallet "sharing a score with itself".
        tie_sizes = Counter(round(row[0], 6) for row in scored)
        tie_groups = sum(1 for size in tie_sizes.values() if size > 1)
        tied = sum(size for size in tie_sizes.values() if size > 1)

        # The chain caveat goes above the list rather than into the note below it:
        # it says the numbers under it mean less than they look, and a reader who
        # takes the number and skips the paragraph is the one it exists for.
        # One sentence per fact, and each names what it is about. The fallback
        # sentence names the wallets, because "discount those rows" is advice a
        # reader cannot follow when the rows are only counted. The retry sentence
        # reads the status rather than the count: a retried wallet can still come
        # back cut at the page cap, and calling that complete would be the same
        # mistake as scoring a refused read as an empty history.
        history_fallback_note = None
        if fallbacks:
            named = [
                (profiles[address].display_address, wallet_reads[address][0])
                for address in sorted(fallback_addresses)[:MAX_NAMED_FALLBACKS]
            ]
            named_text = ", ".join(f"{address} ({source})" for address, source in named)
            more = len(fallback_addresses) - len(named)
            if more > 0:
                named_text += f" and {more} more"
            sources = {wallet_reads[address][0] for address in fallback_addresses if wallet_reads.get(address)}
            whole_list = fallbacks >= widened
            if whole_list and len(sources) == 1:
                # Every widened wallet came through the same stand-in, so there is
                # no "rest of the list" on the primary provider to differ from.
                # Saying there was one was the note describing a payload it was
                # not looking at.
                history_fallback_note = (
                    f"All {count(widened, 'widened wallet')} {agree(widened, 'was', 'were')} read from "
                    f"{next(iter(sources))} after the first provider refused: {named_text}. Every score in "
                    "this ranking rests on that one source, so the order is this case's order on this "
                    "provider, not a fixed property of the wallets."
                )
            else:
                history_fallback_note = (
                    f"{fallbacks} of the {count(widened, 'widened wallet')} {agree(fallbacks, 'was', 'were')} read from a second source because "
                    f"the first refused: {named_text}. Their scores rest on a different provider than the "
                    "rest of the list, and the order can move with them: a wallet here may sit above or "
                    "below a neighbour it would not sit beside on one source alone. Read the order as this "
                    "case's order, not a fixed property of the wallet."
                )

        history_retry_note = None
        if retried_reads:
            capped = sum(
                1 for address in retried_addresses if wallet_reads[address][1] == HISTORY_PAGE_CAP
            )
            if capped:
                history_retry_note = (
                    f"{count(retried_reads, 'wallet')} answered only on a second attempt, and {capped} of them "
                    "were still cut at the page cap, so "
                    f"{agree(retried_reads, 'its history is', 'their history is')} partial and "
                    f"{agree(retried_reads, 'its score rests', 'their scores rest')} on a truncated window."
                )
            else:
                history_retry_note = (
                    f"{count(retried_reads, 'wallet')} answered only on a second attempt; "
                    f"{agree(retried_reads, 'its history is', 'their history is')} complete and "
                    f"{agree(retried_reads, 'its score is', 'their scores are')} on the same footing as the rest of the list."
                )

        window_only_note = None
        if window_only:
            window_only_note = (
                f"Scores here use only each wallet's activity inside this case's block window. The "
                f"wider fetched history is available on Ethereum only, so a {chain} case is scored on "
                "the window the trace already holds."
            )

        return MlRiskAssessment(
            chain=chain,
            model_name=self.model.name,
            model_version=self.model.version,
            trained_on=self.model.trained_on,
            feature_schema_version=self.model.feature_schema_version,
            decision_threshold=self.model.decision_threshold,
            exit_hop=exit_hop,
            ranking=ranking,
            recipients=recipients,
            recipients_total=recipients_total,
            window_only_note=window_only_note,
            history_fallback_note=history_fallback_note,
            history_retry_note=history_retry_note,
            wallets_scored=len(profiles),
            provisional=self.model.provisional,
            note=_note(
                exit_hop,
                len(ranking),
                self.model,
                len(findings),
                widened=widened,
                chain=chain,
                recipients=len(recipients),
                recipients_total=recipients_total,
                tied=tied,
                tie_groups=tie_groups,
                transfers_used=len(events),
                from_receipts=scored_from_receipts,
            ),
        )


def _lowercase_nodes(graph: nx.DiGraph) -> dict[str, str]:
    return {str(node).lower(): node for node in graph.nodes}


def _hops_from(graph: nx.DiGraph, node_lookup: dict[str, str], source: str, address: str) -> int | None:
    source_node = node_lookup.get(source.lower())
    target_node = node_lookup.get(address.lower())
    if source_node is None or target_node is None:
        return None
    try:
        edges = nx.shortest_path_length(graph, source=source_node, target=target_node)
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None
    # The graph alternates wallet and transaction nodes, so two edges are one hop.
    return max(1, math.ceil(edges / 2))


def _widening_targets(eligible, profiles, model, limit):
    """The wallets worth spending a history fetch on.

    Every wallet that can appear in the ranking is scored on its case window
    first, and only the best ``limit`` of those are widened. That keeps the
    fetch count flat as a case grows: a 400-wallet case would otherwise make
    400 API calls inside one request. A wallet outside this pre-selection keeps
    its case-window features, so widening cannot promote it into a view it
    would not otherwise have been shown in.
    """

    if limit <= 0:
        return []
    scored = sorted(
        ((model.score(profiles[address].features)[0], address) for address, _ in eligible),
        key=lambda row: (-row[0], row[1]),
    )
    return [address for _, address in scored[:limit]]


def _thin_evidence_note(transfers_used: int) -> str | None:
    """One sentence when a score rests on too few transfers to be stable.

    Not a warning about the wallet: a warning about the arithmetic. Below
    THIN_EVIDENCE_TRANSFERS the features are ratios over a handful of rows, so
    the score moves further on one transfer than a full history would. The
    count is always shown; this sentence is shown only where it matters.
    """

    if transfers_used >= THIN_EVIDENCE_TRANSFERS:
        return None
    noun = "transfer" if transfers_used == 1 else "transfers"
    return (
        f"This score rests on {transfers_used} {noun}, so it is less stable than one built on a fuller "
        "history."
    )


def _band(score: float, model: RiskModel) -> str:
    if score >= model.high_band:
        return "high"
    if score >= model.medium_band:
        return "medium"
    return "low"


def _explain(drivers: list[Driver]) -> str:
    pushing = [driver for driver in drivers if driver.raises][:MAX_DRIVERS] or drivers[:MAX_DRIVERS]
    parts = [f"{driver.label} = {_format_value(driver)} ({driver.contribution:+.2f})" for driver in pushing]
    return "Ranked on: " + ", ".join(parts)


def _format_value(driver: Driver) -> str:
    if driver.feature.endswith(("_pattern", "_anomaly", "_touchpoint")):
        return "yes" if driver.value >= 0.5 else "no"
    return f"{driver.value:g}"


STRUCTURAL_ROLES = ("holds_value", "passed_value_on", "funded_the_case")


def structural_order(
    events: list[DecodedTransferEvent],
    *,
    target: str,
    graph: nx.DiGraph | None = None,
    exchange_addresses: frozenset[str] = frozenset(),
    protocol_addresses: frozenset[str] = frozenset(),
    partial_addresses: frozenset[str] = frozenset(),
    limit: int = MAX_RANKED,
) -> list[NativeStructuralRank]:
    """Order the wallets of a native-value case by what they did with the money.

    No model was fitted on the chain's own coin, so there is no score to give and
    inventing one would be worse than the order. The rule is stated in the report
    and is the rule an investigator applies by hand:

    1. wallets that received value from this case and kept it, largest first -
       that is where the money sits;
    2. wallets that received it and paid it on, largest received first - the
       pass-through, where the next hop leaves from;
    3. wallets that only paid into the case, largest paid first - a pool or a
       router that lost money is where the funds came from, not a suspect.

    Measured on the Euler exploit, this puts the wallet that took the 88,752 ETH
    first and the two pools last, which scoring the same rows with the token model
    got the other way round.
    """

    target_key = target.lower()
    token_contracts = {event.contract_address.lower() for event in events}
    excluded = set(exchange_addresses) | set(protocol_addresses) | token_contracts | {target_key}
    received: dict[str, float] = {}
    sent: dict[str, float] = {}
    display: dict[str, str] = {}
    blocks: dict[str, list[int]] = {}
    hashes: dict[str, list[str]] = {}
    symbol_by_wallet: dict[str, str] = {}
    for event in events:
        sender = event.from_address.lower()
        recipient = event.to_address.lower()
        display.setdefault(sender, event.from_address)
        display.setdefault(recipient, event.to_address)
        sent[sender] = sent.get(sender, 0.0) + event.amount
        received[recipient] = received.get(recipient, 0.0) + event.amount
        for address in (sender, recipient):
            blocks.setdefault(address, []).append(event.block_number)
            bucket = hashes.setdefault(address, [])
            if event.tx_hash not in bucket:
                bucket.append(event.tx_hash)
            symbol_by_wallet.setdefault(address, event.token_symbol)

    rows: list[tuple[int, float, str, str, float, float]] = []
    for address in set(received) | set(sent):
        if address in excluded:
            continue
        into = received.get(address, 0.0)
        out = sent.get(address, 0.0)
        if into > 0 and out == 0:
            role, tier, order_value = "holds_value", 0, into
        elif into > 0:
            role, tier, order_value = "passed_value_on", 1, into
        elif out > 0:
            role, tier, order_value = "funded_the_case", 2, out
        else:
            continue
        rows.append((tier, order_value, address, role, into, out))
    rows.sort(key=lambda item: (item[0], -item[1], item[2]))

    hops = _lowercase_nodes(graph) if graph is not None else {}
    order: list[NativeStructuralRank] = []
    for index, (_tier, _value, address, role, into, out) in enumerate(rows[:limit], start=1):
        wallet_blocks = blocks.get(address) or [0]
        symbol = symbol_by_wallet.get(address, "ETH")
        if role == "holds_value":
            justification = (
                f"Received {into:,.6g} {symbol} from this case and sent nothing on inside the window, "
                "so the money is sitting here."
            )
        elif role == "passed_value_on":
            justification = (
                f"Received {into:,.6g} {symbol} and paid {out:,.6g} on inside the window: a pass-through, "
                "so the next hop leaves from here."
            )
        else:
            justification = (
                f"Paid {out:,.6g} {symbol} into this case and received nothing in the window: a source of "
                "the funds, not a destination."
            )
        hops_from_root = _hops_from(graph, hops, target, address) if graph is not None and hops else None
        order.append(
            NativeStructuralRank(
                rank=index,
                address=display.get(address, address),
                role=role,
                received=round(into, 6),
                sent=round(out, 6),
                net=round(into - out, 6),
                token_symbol=symbol,
                hops_from_root=hops_from_root,
                first_block=min(wallet_blocks),
                last_block=max(wallet_blocks),
                tx_hashes=hashes.get(address, [])[:5],
                justification=justification,
                partial=address in partial_addresses,
                partial_note=PARTIAL_NOTE if address in partial_addresses else None,
            )
        )
    return order


def _structural_note(exit_hop: ExitHop | None, order: list[NativeStructuralRank]) -> str:
    """What a reader is told instead of a score on a native-value case."""

    lead = (
        "No wallet is scored on this case: the window moved the chain's own coin rather than tokens, and the "
        "model was fitted on token-transfer behaviour. Scored on native rows it put the pools the funds came "
        "from above the wallet they were paid to, which is why no score is shown."
    )
    if not order:
        return (
            lead
            + " There is no wallet to order either: nothing in the window received or paid native value "
            "beyond the traced wallet itself."
        )
    if exit_hop is None:
        shape = (
            "The order below is structural, not a model score: the traced wallet sent no native value in this "
            "window, so there is no exit hop and the order follows the value that moved around it."
        )
    else:
        shape = (
            "The order is structural, not a model score: the wallets holding value from this case come first, "
            "largest first; then the wallets that received it and paid it on; then the wallets that only paid "
            "into it, because a pool that lost money is not a suspect."
        )
    return f"{lead} {shape}"


def _note(
    exit_hop: ExitHop | None,
    ranked: int,
    model: RiskModel,
    findings: int,
    *,
    widened: int = 0,
    chain: str = "ethereum",
    recipients: int = 0,
    recipients_total: int = 0,
    tied: int = 0,
    tie_groups: int = 0,
    transfers_used: int = 0,
    from_receipts: bool = False,
) -> str:
    parts: list[str] = []
    if exit_hop is None and transfers_used == 0:
        # With nothing fetched, "every transfer landed on an exchange" is a
        # claim about transfers that were never read.
        parts.append(
            "No transfers from this wallet appeared in the blocks read, so there is no exit hop to "
            "report. The ranking covers the whole case instead."
        )
    elif exit_hop is None:
        parts.append(
            "No exit hop found: every transfer out of the traced wallet landed on an exchange, "
            "a token contract or a known protocol. The ranking covers the whole case instead."
        )
    elif ranked and from_receipts:
        # Nothing moved on inside the window, so the order is over the wallets
        # that received value and stopped. Where their scores are equal the
        # order is a tie-break, and the row is a candidate rather than a finding.
        parts.append(
            "Nothing moved on below the exit hop inside this window, so the order below is the wallets that "
            "received value and kept it, scored on the transfer behaviour each one shows in this case. Where "
            "scores are equal the order is a tie-break and not a judgement, so read a row here as a candidate "
            "rather than as a finding."
        )
    elif ranked:
        parts.append(
            f"{count(ranked, 'wallet')} ranked downstream of the exit hop. Scores use only the transfer "
            "behaviour of each wallet, and every entry lists the features that drove it."
        )
    else:
        # The exit hop is there and nothing was scored below it. "0 wallets
        # ranked" leaves the reader to work out whether the funds stopped moving
        # or the ranking failed; this sentence says which.
        parts.append(
            "Nothing is ranked below the exit hop: the funds did not move again inside this window, so there "
            "is no downstream movement to order. The exit hop above is the evidence on this case."
        )
    if widened:
        parts.append(
            f"{widened} of the ranked {plural(ranked, 'wallet')} {agree(widened, 'was', 'were')} scored on a wider fetched history "
            "than this case's block window."
        )
    if recipients:
        shown = "" if recipients_total <= recipients else f" (the {recipients} largest of {recipients_total})"
        parts.append(
            f"{count(recipients_total, 'wallet')} received a transfer in this window and did nothing else{shown}, so "
            f"{agree(recipients_total, 'it is listed as a recipient', 'they are listed as recipients')} without a score. "
            "A single receipt carries no behaviour "
            "to judge: every wallet in that shape has the same features, and scoring it would put "
            "the same low number on all of them."
        )
    if tied:
        groups = "one group" if tie_groups == 1 else f"{tie_groups} groups"
        parts.append(
            f"{count(tied, 'wallet')}, in {groups}, {agree(tied, 'shares', 'share')} an identical score, so the order among "
            f"{agree(tied, 'it', 'them')} is alphabetical and not a ranking."
        )
    if findings:
        parts.append(
            f"{count(findings, 'rule finding')} on this case {agree(findings, 'is', 'are')} reported separately from the score."
        )
    if model.caveat:
        parts.append(model.caveat)
    return " ".join(parts)
