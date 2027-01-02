from __future__ import annotations

import logging
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from app.core.chains import get_chain_config, resolve_fallback_rpc_url, resolve_rpc_url, window_blocks_for
from app.core.config import APP_DIR, Settings
from app.core.exceptions import (
    AnalysisTimeoutError,
    AnalysisTooLargeError,
    AnalyzerError,
    DecodeError,
    UnsupportedTargetError,
)
from app.models.schemas import (
    AnalysisMetadata,
    AnalyzeRequest,
    DecodedTransferEvent,
    SankeyPayload,
    ValueReadRow,
)
import os
from pathlib import Path
from typing import Any

from app.services.cases import CaseStore
from app.services.complaint import ExchangeRegistry
from app.services.conservation import asset_display_name, build_conservation, dominant_token, wallet_flows, wallets_needing_opening_balance
from app.services.reporting import amount_unit_line as amount_unit_line_for
from app.services.reporting import graph_dust_note as graph_dust_note_for
from app.services.persistence import BUILD_ID
from app.services.admission import admit
from app.services.attribution import DEFAULT_DUST_THRESHOLD, build_trail
from app.services.coverage import build_coverage
from app.services.plain_summary import build_plain_summary
from app.core.addressing import address_key, codec_for_family
from app.services.entity_labels import annotate_assessment, annotate_candidates, annotate_graph, attribution_highlights
from app.services.exit_hop import resolve_exit_hop
from app.services.walk_jobs import WalkJobStore
from app.services.watchlist import WatchlistStore
from app.services.decoder import TransferDecoder
from app.services.etherscan import EtherscanClient
from app.services.feature_store import FeatureStore
from app.services.graph_builder import GraphConstructionFactory
from app.services.heuristics import ForensicsHeuristicsEngine
# The ranking model lives in a private package. This module works either way: the
# deployed service sets SKELF_REQUIRE_MODEL=1 and refuses to start without it,
# while a clone runs unranked and says so on the page.
from app.services.model_gate import (
    MODEL_INSTALLED,
    MlRiskEngine,
    MODEL_NOT_INSTALLED_POINTER,
    ranking_supported,
    unranked_assessment,
)
from app.services.native_transfers import ChainNativeProvider, NativeTransferCache, NativeTransferProvider
from app.services.tron_native import TronNativeProvider
from app.services.wallet_history import HistoryBudget, WalletHistoryCache, WalletHistoryProvider
from app.services.ingestion import IngestionEngine
from app.services.persistence import AnalysisCache, provider_fingerprint
from app.services.reporting import (
    CASE_NOT_RANKED_POINTER,
    UseCaseReportBuilder,
    point_away_from_a_missing_ranking,
    point_away_from_an_indistinct_ranking,
    where_the_ranked_wallets_sit,
    one_band_sentence,
)
from app.services.serializer import D3PayloadSerializer
from app.services.tron_client import TronClient, credits_spent, reset_credits_spent
from app.services.web3_client import EthereumClient, provider_label
from app.services.plain_text import agree, count


logger = logging.getLogger(__name__)

# Above this many logs, decoding is prioritised by transfer value rather than by
# block order: a 675-log window decodes in about a minute on a free provider, and
# a budget cut in block order leaves a case that read everything and shows the
# cheapest transfers.
DECODE_PRIORITY_THRESHOLD = 200


def _decode_priority(log: dict[str, Any], root: str) -> tuple[int, int]:
    """What to decode first when the budget cannot cover every log.

    The root's own transfers come first, always, because they are what the exit
    hop is chosen from: order them by value and a cut keeps the big transfers and
    drops a small early one, which moves the exit hop from one asset to another
    between runs of the same case - measured on WazirX, where a 4.1 GNO transfer
    at block 20331573 and a 15,298 ETH transfer at 20331578 took turns being named.
    Everything else is decoded largest first, so a cut keeps the money.
    """

    root_key = str(root).lower()
    topics = log.get("topics") or []
    neighbours = []
    for topic in topics[1:3]:
        text = str(topic).removeprefix("0x")
        if len(text) == 64:
            neighbours.append("0x" + text[-40:].lower())
    return (0 if root_key in neighbours else 1, -_transfer_value_of(log))


def _transfer_value_of(log: dict[str, Any]) -> int:
    try:
        return int(str(log.get("data", "0x0")), 16)
    except (TypeError, ValueError):
        return 0


def _asset_total(value: float) -> str:
    """An amount a reader can check at a glance: no exponent, no false precision."""

    if abs(value) >= 1000:
        return f"{value:,.0f}"
    return f"{value:,.6g}"


def _hop_totals(events, *, target: str, destination: str) -> dict:
    """What left the traced wallet for this destination inside the window.

    Per asset, in the asset's own units, because this repository carries no price
    source: comparing a GNO amount with a SHIB amount would be comparing units.

    Two facts are picked out of it. The largest by token amount is what a reader
    recognises as the money that left - on WazirX, 5.43 trillion SHIB against a
    published 5.43 trillion - and the sentence says "by token amount" rather than
    implying a value comparison it cannot make. The most transferred is the asset
    the window is mostly made of, which is a different and also useful fact.

    Neither is `dominant_token`: that counts transfers across the whole case and
    breaks ties arbitrarily, so on a window with two hundred single-transfer
    assets it returns whichever tie it met first. Here the set is only what the
    traced wallet sent to one destination, so an airdrop cannot inflate it - an
    airdrop arrives, it is not paid out by the victim.
    """

    totals: dict[str, list[float]] = {}
    target_key = str(target).lower()
    destination_key = str(destination).lower()
    for event in events:
        if event.from_address.lower() != target_key or event.to_address.lower() != destination_key:
            continue
        row = totals.setdefault(event.token_symbol or "?", [0.0, 0])
        row[0] += float(event.amount)
        row[1] += 1
    if not totals:
        return {"assets": 0, "transfers": 0, "largest": None, "most_transferred": None}
    largest = max(totals.items(), key=lambda item: (item[1][0], item[0]))
    most = max(totals.items(), key=lambda item: (item[1][1], item[1][0], item[0]))
    return {
        "assets": len(totals),
        "transfers": int(sum(values[1] for values in totals.values())),
        # Every asset, in its own units. The sentence names the one the hop is in
        # and says how many others there were; it never picks a largest across
        # them, because two assets are two units and this payload has no price.
        "by_asset": {symbol: (values[0], int(values[1])) for symbol, values in totals.items()},
        "largest": (largest[0], largest[1][0], int(largest[1][1])),
        "most_transferred": (most[0], most[1][0], int(most[1][1])),
    }


def exit_hop_highlight(
    hop,
    *,
    ranking_available: bool = True,
    native: bool = False,
    events=None,
    target: str = "",
    dominant: str = "",
) -> str:
    """The first highlight: where the funds went first, and what the two lists are.

    The two lists start from different places. The value list measures hops
    from the traced wallet, undirected, and is sorted by value; the risk
    ranking scores what the model scores, which on an incident is the wallets
    downstream of this hop and on any other profile is the whole case. On the
    documented TRON case the two lists share one address and the exit hop is
    not in the value list at all, so a sentence saying the value list starts
    here described a correspondence nothing computes.

    On a chain the model does not rank there is no second list, so the pointer
    goes to what the case does carry: the rule findings and the exit hop.

    The hop itself is a structural fact - the first destination that is not
    infrastructure - and it is named by address and block. What left for it is
    reported per asset, because the first transfer out is not the case: on
    WazirX the first was 4.1 GNO while the drain was 5.43 trillion SHIB, and a
    sentence leading with the GNO made a $235M theft read as a rounding error.
    """

    where = (
        "so it is not the same list as the risk ranking, which is the one that says which "
        "wallet to read first."
        if ranking_available
        else "On this chain the report ranks nothing, so read the rule findings and the exit hop."
    )
    coin = f"{hop.token_symbol}, the chain's own coin rather than a token" if native else hop.token_symbol
    # An ERC-721 "amount" is a count of tokens, not a sum of money: the exit-hop
    # block on the same page says so, and this sentence used to call it funds.
    standard = str(getattr(hop, "asset_standard", "") or "").upper()
    totals = _hop_totals(events, target=target, destination=hop.address) if events else {}
    if standard in {"ERC721", "TRC721"}:
        lead = (
            f"The first asset out left the traced wallet to {hop.address} at block {hop.block_number} "
            f"({hop.amount:g} {coin}). It is one unit of a non-fungible token, not a sum of money. "
            "The list below is nearest first, with hops counted from the traced wallet"
        )
    elif totals and totals["largest"]:
        # The hop is the structural fact; the number beside it is the largest
        # amount that left for it, named as an amount and not as a value, then how
        # many other assets there were. Listing the assets alphabetically made a
        # two-hundred-million-dollar theft read as a column of dust, and put the
        # one figure a buyer checks inside "and 194 other assets".
        # The lead names the largest raw amount, and says in the same breath what
        # that means. "The largest amount that left for it" compared two units and
        # told a reader a 53 ETH hop was 1.5 million of something; dropping the
        # figure instead lost the number a buyer checks against the public record,
        # which on WazirX is the 5.43 trillion SHIB drain rather than the 4.1 GNO
        # that left first. So the superlative stays and is pinned to what it
        # measures: a count of units in one asset, not a value, and not comparable
        # with the others.
        symbol, amount, count = totals["largest"]
        others = totals["assets"] - 1
        if not others:
            # One asset left for this destination, so there is nothing to compare
            # it with and the sentence is unchanged: the amount, in its own units.
            parts = [
                f"Funds first left the traced wallet for {hop.address} at block {hop.block_number}.",
                f"Inside this window that destination received {_asset_total(amount)} {symbol} from the "
                f"traced wallet, counted in {symbol}'s own units.",
                "Amounts are in each asset's own units.",
            ]
        else:
            parts = [
                f"Funds first left the traced wallet for {hop.address} at block {hop.block_number}.",
                f"Inside this window that destination received {totals['assets']} assets from the traced "
                "wallet.",
                f"The biggest by unit count is {_asset_total(amount)} {symbol}, which is a count of "
                f"{symbol} and not a value, and it is not comparable with the other {others}.",
            ]
        if native and symbol == hop.token_symbol:
            parts.append(f"{symbol} here is the chain's own coin rather than a token.")
        parts.append("The list below is nearest first, with hops counted from the traced wallet")
        lead = " ".join(parts)
    else:
        lead = (
            f"Funds first left the traced wallet to {hop.address} at block {hop.block_number} "
            f"({hop.amount:g} {coin}). The list below is nearest first, "
            "with hops counted from the traced wallet"
        )
    return f"{lead}, {where}" if ranking_available else f"{lead}. {where}"


class _StageTimer:
    """Elapsed time at each stage of one trace, logged once.

    The budget guard can stop the walk and the decode loop, and a case still ran
    past two minutes, so the next fix has to be aimed at the stage that actually
    spends the time rather than at whichever one is easiest to guard. This prints
    one line per trace with the split, which is what tells them apart.
    """

    def __init__(self, target: str = "") -> None:
        self.started = time.monotonic()
        self.last = self.started
        self.stages: dict[str, float] = {}
        self.target = target

    def mark(self, name: str) -> None:
        now = time.monotonic()
        elapsed = round(now - self.last, 2)
        self.stages[name] = elapsed
        self.last = now
        # Logged as each stage ends, not only at the end of the trace: a trace
        # killed at its budget never reaches the closing line, and the stage it
        # was in when it died is the one worth knowing about.
        logger.info(
            "trace_stage",
            extra={"target": self.target, "stage": name, "stage_seconds": elapsed,
                   "trace_seconds": round(now - self.started, 2)},
        )

    def log(self, target: str, chain: str) -> None:
        logger.info(
            "trace_stage_timings",
            extra={
                "target": target,
                "chain": chain,
                "total_seconds": round(time.monotonic() - self.started, 2),
                "stages": self.stages,
            },
        )


class AnalysisBudget:
    """A wall-clock ceiling for one trace, checked at stage boundaries.

    The slot this trace holds is the whole demo: one root whose window held
    every WETH transfer held it for over eight minutes while /api/health stayed
    green and every other visitor got "busy". A trace that passes its budget is
    stopped at the next boundary, so the slot comes back and the visitor gets a
    sentence they can act on.
    """

    def __init__(
        self,
        seconds: float,
        *,
        max_logs: int | None = None,
        max_addresses: int | None = None,
    ) -> None:
        self.seconds = float(seconds)
        # Work the trace may do, counted in the things it reads rather than in
        # seconds. A cut by wall clock depends on how busy the provider was, so
        # the same window came out as 134, 57 and 66 nodes on three runs. A cut
        # by logs and addresses is a function of the window and the chain, so the
        # same window reads the same slice every time, and a partial answer is
        # reproducible instead of random.
        self.max_logs = max_logs
        self.max_addresses = max_addresses
        self.logs_read = 0
        self.addresses_read = 0
        self.started = time.monotonic()
        # Set by a walk that stopped itself inside the budget: which budget ran
        # out and what it covered. Empty when the trace finished.
        self.stopped_reason = ""
        self.stopped_note = ""

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    @property
    def deadline(self) -> float:
        """The monotonic instant the trace must stop by.

        Stage boundaries are not enough on their own: one provider call can sit
        in a retry loop for longer than the whole budget, so the client reads
        this too and gives up inside the call.
        """
        return self.started + self.seconds

    def remaining(self) -> float:
        return self.seconds - self.elapsed

    def set_work(self, *, logs: int | None = None, addresses: int | None = None) -> None:
        """Record the work done so far. Monotone, so a later stage cannot undo it."""

        if logs is not None:
            self.logs_read = max(self.logs_read, int(logs))
        if addresses is not None:
            self.addresses_read = max(self.addresses_read, int(addresses))

    @property
    def exhausted(self) -> bool:
        """Whether the trace has spent its work budget.

        This is the question the walk asks instead of ``expired``: it is a fact
        about the window and the chain, not about the provider's mood, so the
        same case stops in the same place on every run.
        """

        if self.max_logs is not None and self.logs_read >= int(self.max_logs):
            return True
        if self.max_addresses is not None and self.addresses_read >= int(self.max_addresses):
            return True
        return False

    @property
    def expired(self) -> bool:
        """Whether the budget is spent, as a question rather than an exception.

        A walk that asks this stops at the next step and keeps what it read. The
        exception is only for the stages where stopping means abandoning the
        trace; inside the walk, stopping means a shorter honest answer.
        """

        return self.elapsed > self.seconds

    def check(self, stage: str) -> None:
        if self.elapsed <= self.seconds:
            return
        if self.stopped_reason:
            # The walk already stopped itself and kept what it read. Raising now
            # would throw that away and hand the reader the nothing this guard
            # exists to avoid, so the rest of the report is built from the partial
            # trace. The grace is a fixed slice rather than a fraction, because a
            # short budget multiplied by a quarter is no time at all: a 30-second
            # case with a partial in hand had 7 seconds to finish the report.
            if self.elapsed <= self.seconds + 45:
                return
        raise AnalysisTimeoutError(
            f"The trace passed its {int(self.seconds)}-second budget at {stage} and was stopped. "
            "Narrow the block window, lower the trace depth, or start from a smaller wallet.",
            details={
                "stage": stage,
                "elapsed_seconds": round(self.elapsed, 1),
                "budget_seconds": int(self.seconds),
            },
        )


def estimate_root_load(
    chain: str,
    client: Any,
    target: str,
    from_block: int,
    to_block: int,
    budget_logs: int,
    budget_addresses: int = 400,
    probe_seconds_budget: float = 15.0,
    contract_root_max_blocks: int = 200,
    *,
    depth: int = 1,
    widen_pages: int = 0,
    widen_wallets: int = 0,
    seconds_budget: float = 90.0,
    call_seconds_floor: float = 0.15,
) -> None:
    """Refuse a root whose own activity cannot fit the budget, before the walk.

    One block of the window is read from both directions and multiplied by the
    window. It is an estimate and it says so: a contract like WETH answers with
    thousands of transfers in a single block, and the point is to refuse that in
    a second rather than after the instance is already stuck.
    """

    if get_chain_config(chain).family == "tron" and getattr(client, "is_contract", None):
        # A contract root is refused outright on TRON; a wallet's own load is
        # bounded by the address cap, so the probe would only cost credits.
        return
    read_contract = getattr(client, "get_transfer_logs_for_contract", None)
    read_participant = getattr(client, "get_transfer_logs_for_participant", None)
    if read_contract is None or read_participant is None:
        return
    blocks = max(1, int(to_block) - int(from_block) + 1)
    # A contract root's activity grows with the window and nothing else bounds
    # it: a token contract at a thousand blocks was the case that walked past
    # every estimate and held the demo. Wallets are bounded by the address cap;
    # a contract is bounded here, by the window it is asked to read.
    contract_check = getattr(client, "is_contract", None)
    if not callable(contract_check):
        # Never silent: without this probe the contract-root window cap is off,
        # and a contract root walks the whole window it was asked for.
        logger.warning("contract_check_unavailable client=%s", type(client).__name__)
    if callable(contract_check):
        try:
            is_contract_root = bool(contract_check(target))
        except AnalyzerError:
            is_contract_root = False
        if is_contract_root and blocks > contract_root_max_blocks:
            # A contract root's window is bounded, and the bound used to be a
            # refusal: the reader was told to narrow it themselves and given
            # nothing. The window it can read is knowable, so it is read and the
            # cut is stated.
            return contract_root_max_blocks
    # One block is a sample of a window, and a quiet block is a lie: the first
    # WETH window looked empty because the block sampled happened to carry
    # nothing for it, while the walk behind it still took minutes. Read both
    # ends and the middle, and judge the window by its busiest.
    samples = sorted({int(from_block), int(to_block), (int(from_block) + int(to_block)) // 2})
    started = time.monotonic()
    probe = 0
    root_logs: list[dict[str, Any]] = []
    try:
        for block in samples:
            block_logs = read_contract(target, block, block)
            probe = max(probe, len(block_logs), len(read_participant(target, block, block)))
            if len(block_logs) > len(root_logs):
                root_logs = block_logs
    except AnalyzerError:
        # A provider that refuses the probe is a different failure, and the walk
        # reports it with its own message rather than this one guessing.
        return
    # The probe reads one block. When even that is slow, the window behind it
    # is not something a single trace can answer: the request would spend its
    # budget waiting on the provider before the walk had read anything.
    probe_seconds = time.monotonic() - started
    if probe_seconds > probe_seconds_budget:
        raise AnalysisTooLargeError(
            f"This root is too large for one trace: reading one block of its activity took "
            f"{probe_seconds:.0f}s, and the {blocks}-block window asks for {blocks} times that. "
            "Narrow the block window, lower the trace depth, or start from the wallet that received the funds.",
            details={
                "chain": chain,
                "target": target,
                "blocks": blocks,
                "probe_seconds": round(probe_seconds, 1),
                "probe_seconds_budget": probe_seconds_budget,
            },
        )
    estimate = probe * blocks
    # Transfers are the visible cost; addresses are the real one. Every
    # counterparty is another provider call, and one block of a busy contract
    # can hold dozens of them. A root that fans out to a thousand addresses
    # spends the whole budget waiting on latency, whatever its log count says.
    counterparties = {
        neighbor for log in root_logs for neighbor in _neighbors(log) if neighbor
    }
    estimate_addresses = max(1, len(counterparties)) * blocks
    # The address estimate above counts one hop. The walk goes further, and each
    # address it reaches can also be asked for its own history - so the number of
    # provider calls is addresses, times the hops that expand them, times the
    # widening reads per address. That product, not the block count, is what the
    # 120-second slot is spent on, and it is why a 21-block case at a 50-block cap
    # ran out of slot while a 110-block case at a 100-block cap did not.
    hops = max(1, min(int(depth), 4))
    widening = 1 + (int(widen_pages) if int(widen_wallets) else 0)
    estimated_calls = max(1, len(counterparties)) * blocks * hops * widening
    # Three probe blocks were read, so the probe gives an observed latency per
    # call. It also runs before any widening, and on a warm connection it can
    # come back in milliseconds while the walk behind it pays a real round trip
    # on every address - so the estimate never assumes faster than a floor.
    per_call = max(probe_seconds / max(1, len(samples)), float(call_seconds_floor))
    estimated_seconds = estimated_calls * per_call
    if estimate <= budget_logs and estimate_addresses <= budget_addresses and estimated_seconds <= seconds_budget:
        return
    # One refusal, carrying every estimate that went over, so a reader can act on
    # the one they can change: a narrower window, a shallower trace, or the wallet
    # that received the funds. Time leads when it is what binds, because that is
    # the budget the slot is actually made of.
    per_block_seconds = max(estimated_seconds / blocks, 0.001)
    blocks_that_fit = max(1, int(seconds_budget / per_block_seconds))
    details = {
        "chain": chain,
        "target": target,
        "transfers_in_first_block": probe,
        "addresses_in_first_block": len(counterparties),
        "blocks": blocks,
        "estimated_transfers": estimate,
        "estimated_addresses": estimate_addresses,
        "estimated_calls": estimated_calls,
        "estimated_seconds": round(estimated_seconds, 1),
        "seconds_budget": seconds_budget,
        "blocks_that_fit": blocks_that_fit,
        "depth": hops,
        "budget_logs": budget_logs,
        "budget_addresses": budget_addresses,
    }
    # Nothing above fits, so the question changes from "does this window fit" to
    # "how much of it does". The window that fits is returned and the caller reads
    # that much and says where it stopped: a case that returns the part it could
    # read is worth more than a refusal that returns nothing, and the estimate is
    # still what stops a busy contract from holding the instance.
    by_logs = budget_logs // max(1, probe)
    by_addresses = budget_addresses // max(1, len(counterparties))
    by_seconds = int(seconds_budget / max(per_block_seconds, 0.001))
    fits = max(1, min(blocks, by_logs, by_addresses, by_seconds))
    return fits if fits < blocks else None


def _neighbors(log: dict[str, Any]) -> list[str]:
    from app.services.ingestion import extract_transfer_neighbors

    return extract_transfer_neighbors(log)


def refuse_contract_root(chain: str, client: Any, target: str) -> None:
    """Stop a trace whose root is a contract on a chain that cannot follow one.

    On EVM a token contract as the root is a real question - who moved this
    token - and the contract-scoped query answers it. On TRON the same address
    goes through the participant-scoped endpoint, which answers with every
    transfer of the contract, and the case that came out of it described USDT as
    a suspicious root wallet with 3,585 nodes below it and named exchange
    candidates to address a freeze to. None of that was a case.
    """

    if get_chain_config(chain).family != "tron":
        return
    checker = getattr(client, "is_contract", None)
    if checker is None or not checker(target):
        return
    raise UnsupportedTargetError(
        "This address is a token contract, not a wallet. A TRON trace follows a wallet, and "
        "following a contract would describe every transfer of the token as that contract's own "
        "dispersal. Trace a wallet that held or received the token instead, or check the contract "
        "on the token check page.",
        details={"chain": chain, "target": target, "root_type": "contract"},
    )


def value_read_rows(events) -> list[ValueReadRow]:
    """What the decoded transfers carried, per asset, in the asset's own units."""

    rows: dict[tuple[str, str], list[float]] = {}
    for event in events:
        key = (event.token_symbol, event.asset_standard or "")
        row = rows.setdefault(key, [0.0, 0.0])
        row[0] += 1
        row[1] += float(event.amount)
    return [
        ValueReadRow(
            token_symbol=asset_display_name(symbol, events),
            asset_standard=standard,
            transfer_count=int(values[0]),
            amount=round(values[1], 6),
        )
        for (symbol, standard), values in sorted(rows.items(), key=lambda item: item[1][1], reverse=True)
    ]


def hop_in_graph_spelling(graph, address: str) -> str:
    """The wallet's own spelling for an address, taken from the graph.

    The exit hop is chosen from transfers, and the row carrying the most value
    can be a native transfer whose address is lowercase while the token rows
    beside it are checksummed. The card prints one wallet, so it prints the
    spelling the graph settled on rather than whichever row won the hop.
    """

    key = address_key(address)
    for node in graph.nodes:
        if address_key(str(node)) == key:
            return str(node)
    return address


class FlowAnalyzer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # The cache follows the deployment: with a database it lives there and
        # survives a restart, which is what makes a warm case worth warming.
        self.cache = AnalysisCache(
            settings.persistence_path,
            ttl_seconds=settings.cache_ttl_seconds,
            database_url=settings.database_url,
        )
        # Which store the cache actually chose, said once at boot. The deployed
        # service answered cache hits in 0.3s while the Supabase table stayed
        # empty, and nothing in the logs could say whether that was Postgres
        # writing elsewhere or the instance's own file. One line settles it.
        logger.info(
            "analysis_cache_backend=%s database_url_configured=%s",
            self.cache.backend,
            bool(settings.database_url),
        )
        # Cases go to the configured database when there is one. A saved case on
        # an ephemeral disk does not survive the next deploy, and two cases were
        # saved and gone within minutes tonight.
        self.cases = CaseStore(settings.persistence_path, database_url=settings.database_url)
        logger.info("case_store_backend=%s", self.cases.backend)
        # The cursor for a batched walk, in the same file as the case store.
        self.walk_jobs = WalkJobStore(settings.persistence_path)
        self.watchlist = WatchlistStore(settings.persistence_path)
        self.exchange_registry = ExchangeRegistry(
            Path(os.getenv("EXCHANGE_REGISTRY_PATH", str(APP_DIR / "data" / "exchanges.json")))
        )
        self.ingestion = IngestionEngine()
        self.decoder = TransferDecoder()
        self.graph_factory = GraphConstructionFactory()
        self.heuristics = ForensicsHeuristicsEngine()
        self.feature_store = FeatureStore(self.heuristics)
        self.ml_risk = MlRiskEngine() if MODEL_INSTALLED else None
        self.wallet_history = WalletHistoryProvider(
            # The database URL when the deployment has one, so the history rows
            # survive a restart the way the analysis cache's do; the SQLite file
            # otherwise, which is what tests and a local run use.
            WalletHistoryCache(
                APP_DIR.parent / "data" / "wallet_history.sqlite3",
                database_url=getattr(self.settings, "database_url", None),
            ),
            budget=HistoryBudget(pages=self.settings.ml_history_pages),
            # The URL is offered to the provider whenever the app has one; the
            # provider only uses it as a fallback, and only when the URL names
            # Alchemy, so this cannot change the primary read. Gating it on a
            # setting meant the fallback never fired on the deployment that
            # needed it, which is the failure this line exists to prevent.
            alchemy_rpc_url=self.settings.ethereum_rpc_url,
            alchemy_pages=self.settings.ml_history_alchemy_pages,
            # Etherscan is the second keyed source and only ever a stand-in: it
            # is asked after the public endpoint and Alchemy have both refused,
            # so a deployment with no key reads exactly what it read before.
            # Either Etherscan key opens the read: ETHERSCAN_HISTORY_API_KEY is
            # the one this was built for, and ETHERSCAN_API_KEY is what "the
            # Etherscan key" means to whoever sets it. With only the second one
            # set, the native read came back "the provider refused that read".
            etherscan_api_key=(
                self.settings.etherscan_history_api_key or self.settings.etherscan_api_key
            ),
            etherscan_base_url=self.settings.etherscan_history_base_url,
            etherscan_pages=self.settings.etherscan_history_pages,
        )
        # Say what this deployment actually does, once, in one line. A setting
        # that silently decided behaviour is how the fallback sat unused on the
        # instance that needed it, and a log line would have shown it at once.
        logger.info(
            "history_chain primary=%s fallback=%s fallback2=%s enabled=%s pages=%s fallback_pages=%s fallback2_pages=%s",
            "blockscout",
            "alchemy" if self.wallet_history.alchemy_ready("ethereum") else "none",
            "etherscan" if self.wallet_history.etherscan_ready("ethereum") else "none",
            self.wallet_history.budget.enabled,
            self.wallet_history.budget.pages,
            self.wallet_history.alchemy_depth(),
            self.wallet_history.etherscan_depth(),
        )
        # The same one-line honesty for the trace chain: which provider answers,
        # and whether a backup from a second company is configured at all. Names
        # only, never the URLs, because a URL carries its key.
        trace_fallback = resolve_fallback_rpc_url("ethereum")
        logger.info(
            "trace_chain chain=ethereum primary=%s fallback=%s",
            provider_label(resolve_rpc_url("ethereum")),
            provider_label(trace_fallback) if trace_fallback else "none",
        )
        # Native value movements, read when a window moved no token at all and, in
        # a mixed window, for the traced wallet only (Swerve's 37.75 ETH was
        # invisible without that). The provider order is the history path's - the public explorer, then
        # Alchemy, then Etherscan - and the rows are cached per address and
        # window, so a second trace of the same case spends no calls on it.
        self.native_transfers = NativeTransferProvider(
            NativeTransferCache(settings.native_cache_path),
            pages=int(getattr(settings, "native_pages_per_address", 2)),
            alchemy_rpc_url=self.settings.ethereum_rpc_url,
            # Either Etherscan key opens the read: ETHERSCAN_HISTORY_API_KEY is
            # the one this was built for, and ETHERSCAN_API_KEY is what "the
            # Etherscan key" means to whoever sets it. With only the second one
            # set, the native read came back "the provider refused that read".
            etherscan_api_key=(
                self.settings.etherscan_history_api_key or self.settings.etherscan_api_key
            ),
            etherscan_base_url=self.settings.etherscan_history_base_url,
        )
        # TRON reads its own coin through its own client: TronGrid's account
        # endpoint is keyed by time, and the block headers are the only honest
        # way to turn a block window into one. The client is built on first use,
        # so a deployment without TRON configured never constructs it.
        self.tron_native = TronNativeProvider(lambda: self.client_for("tron"))
        # One provider per chain, behind the interface the walk already calls:
        # the ingestion engine asks supports(chain) and events_for(...), and does
        # not need to know which chain's reader answered.
        self.native_by_chain = ChainNativeProvider(
            {"ethereum": self.native_transfers, "tron": self.tron_native}
        )
        self.ingestion.native_provider = self.native_by_chain
        self.report_builder = UseCaseReportBuilder()
        self.serializer = D3PayloadSerializer()
        self._clients: dict[str, Any] = {}
        self._etherscan_clients: dict[str, EtherscanClient] = {}
        self._provider_fingerprints: dict[str, str] = {}

    def client_for(self, chain: str) -> Any:
        """One trace client per chain, chosen by chain family.

        Both clients expose the same surface - block range, transfer logs,
        block timestamps, token metadata, an address codec - so ingestion and
        everything after it is written once.
        """

        if chain not in self._clients:
            config = get_chain_config(chain)
            rpc_url = resolve_rpc_url(chain)
            fallback_url = resolve_fallback_rpc_url(chain)
            if config.family == "tron":
                self._clients[chain] = TronClient(self.settings, api_url=rpc_url)
            else:
                self._clients[chain] = EthereumClient(
                    self.settings,
                    rpc_url=rpc_url,
                    fallback_rpc_url=fallback_url,
                )
            # A trace answered partly by the backup is a different provenance
            # from one read straight through the primary, and a cached payload
            # carries the note that says so. The fingerprint includes the backup
            # so a payload cached before one was configured is not served as if
            # it had been read through both.
            fingerprint_key = f"{chain}:{rpc_url}" + (f"|fallback:{fallback_url}" if fallback_url else "")
            self._provider_fingerprints[chain] = provider_fingerprint(fingerprint_key)
        return self._clients[chain]

    def etherscan_for(self, chain: str) -> EtherscanClient:
        if chain not in self._etherscan_clients:
            config = get_chain_config(chain)
            self._etherscan_clients[chain] = EtherscanClient(
                api_key=self.settings.etherscan_api_key,
                base_url=config.explorer_api_url,
                calls_per_second=self.settings.etherscan_calls_per_second,
            )
        return self._etherscan_clients[chain]

    def provider_fingerprint_for(self, chain: str) -> str:
        self.client_for(chain)
        return self._provider_fingerprints[chain]

    def cached(self, request: AnalyzeRequest) -> SankeyPayload | None:
        """A stored answer for this request, read in the caller's own process.

        The cache is SQLite, so a hit is one row and no provider call. It used to
        be looked up inside the analysis child process, which meant paying that
        child's interpreter start and its imports before reading the row: the
        documented case came back in 15.4 seconds with cache_status "hit". The row
        is the same row from either process, so it is read where the request is.
        """

        if not (self.settings.cache_enabled and request.use_cache):
            return None
        return self.cache.get(request, provider_fingerprint=self.provider_fingerprint_for(request.chain))

    def analyze(self, request: AnalyzeRequest, budget: AnalysisBudget | None = None) -> SankeyPayload:
        from app.services import call_meter

        call_meter.reset()
        stages = _StageTimer(request.target)
        client = self.client_for(request.chain)
        fingerprint = self.provider_fingerprint_for(request.chain)
        if self.settings.cache_enabled and request.use_cache:
            cached = self.cache.get(request, provider_fingerprint=fingerprint)
            if cached is not None:
                return cached

        stages.mark("estimate")
        client.ensure_connected()
        if get_chain_config(request.chain).family == "tron":
            reset_credits_spent()
        refuse_contract_root(request.chain, client, request.target)
        if budget is not None:
            # Work limits come from the deployment's own caps, so the slice a
            # wide window reads is a property of the configuration rather than
            # of how fast the provider answered that minute.
            if getattr(budget, "max_logs", None) is None:
                budget.max_logs = int(getattr(self.settings, "analysis_log_budget", 5_000))
            if getattr(budget, "max_addresses", None) is None:
                budget.max_addresses = int(getattr(self.settings, "analysis_address_budget", 400))

        requested_from_block = int(request.from_block)
        requested_to_block = int(request.to_block) if isinstance(request.to_block, int) else None
        resolver = getattr(client, "resolve_block_range", None)
        window_cut_note = ""
        # The user's own count, before any narrowing: coverage reports what was
        # asked for as well as what was read, and a narrowed request must not be
        # allowed to redefine the question.
        requested_blocks = (
            int(request.to_block) - int(request.from_block) + 1
            if isinstance(request.to_block, int)
            else 0
        )
        if resolver is not None:
            resolved_from, resolved_to = resolver(request.from_block, request.to_block)
            readable_to = min(resolved_to, resolved_from + client.max_block_range - 1)
            fits = estimate_root_load(
                request.chain,
                client,
                request.target,
                resolved_from,
                min(resolved_to, resolved_from + client.max_block_range - 1),
                int(getattr(self.settings, "analysis_log_budget", 5_000)),
                int(getattr(self.settings, "analysis_address_budget", 400)),
                float(getattr(self.settings, "analysis_probe_seconds", 15)),
                int(getattr(self.settings, "contract_root_max_blocks", 200)),
                depth=min(int(request.max_depth), 4),
                widen_pages=int(getattr(self.settings, "ml_history_pages", 0) or 0),
                widen_wallets=int(getattr(self.settings, "ml_history_wallets", 0) or 0),
                call_seconds_floor=float(getattr(self.settings, "analysis_call_seconds", 0.15)),
                # The estimate narrows the window on how much work it will be,
                # not on how long it might take: a measured-latency cut made the
                # same window read a different slice on every run. The clock
                # stays as a hard ceiling on a stuck provider, never as the
                # reason a case stops.
                # A large finite number, not infinity: the estimate divides by
                # this to get blocks that fit, and int(inf) raises, which would
                # have crashed every trace whose window reaches the estimate.
                seconds_budget=1e9,
            )
            # The window that fits is read, and the rest is stated rather than
            # refused. A published case is a block range someone else chose; a
            # trace that reads the first part of it and says where it stopped is
            # an answer, and the refusal it replaced was not.
            # The batched walk does not need the window to fit: it reads it in
            # batches across runs, so narrowing here would defeat the point and
            # leave the cursor nothing to continue into.
            if (
                fits is not None
                and 0 < fits < (readable_to - resolved_from + 1)
                and not bool(getattr(self.settings, "batched_walk", False))
            ):
                cut_to = resolved_from + int(fits) - 1
                window_cut_note = (
                    f"This window is {readable_to - resolved_from + 1} blocks and one trace reads "
                    f"{int(fits)} of them at depth {min(int(request.max_depth), 4)}: blocks "
                    f"{resolved_from}-{cut_to} were read and blocks {cut_to + 1}-{readable_to} were not. "
                    "The ranking, the rules and every total below cover the blocks that were read."
                )
                request = request.model_copy(update={"to_block": cut_to})
        if budget is not None:
            budget.check("before the walk")
            # The walk reads through the client, and the client retries on a
            # rate limit. Hand it the deadline so a throttled read cannot spend
            # the budget inside one call that never comes back to this loop.
            setter = getattr(client, "set_deadline", None)
            if setter is not None:
                setter(budget.deadline)

        # Only hand the clock over when there is one: a stub ingestion in the
        # tests keeps the two-argument shape, and production always passes it.
        walk_job = None
        if bool(getattr(self.settings, "batched_walk", False)):
            walk_job = self.walk_jobs.load_or_create(
                chain=request.chain,
                target=request.target,
                from_block=int(request.from_block),
                to_block=int(request.to_block) if isinstance(request.to_block, int) else int(request.from_block),
                depth=min(int(request.max_depth), 4),
            )
        batch_blocks = int(getattr(self.settings, "walk_batch_blocks", 0) or 0)
        # Only handed over when there is a job: a stub ingestion in the tests
        # keeps the two-argument shape, and production only grows the call when
        # the batched walk is switched on.
        batched = (
            {"job": walk_job, "job_store": self.walk_jobs, "batch_blocks": batch_blocks}
            if walk_job is not None
            else {}
        )
        if budget is None:
            ingestion_result = self.ingestion.fetch(request, client, **batched)
        else:
            ingestion_result = self.ingestion.fetch(request, client, clock=budget, **batched)
        stages.mark("walk")
        if budget is not None:
            budget.check("after the transfer fetch")
        decoded_events: list[DecodedTransferEvent] = []
        warnings = list(ingestion_result.warnings)
        if window_cut_note:
            warnings.insert(0, window_cut_note)
            # Coverage has to say the cut was a budget cut, and keep the window
            # the caller asked for rather than the one that was read.
            ingestion_result.blocks_requested = max(
                int(getattr(ingestion_result, "blocks_requested", 0) or 0), requested_blocks
            )
            ingestion_result.blocks_not_read_reason = "budget"
        if not ingestion_result.raw_logs and get_chain_config(request.chain).family == "tron":
            warnings.append(
                "No TRC-20 transfers involving this address in the block window. TRON traces start from a "
                "wallet address; a token contract as the root has no transfers of its own to follow."
            )

        # Decoding is not free either: every log asks for its block timestamp,
        # its token metadata and sometimes its ABI. A case with thousands of
        # logs spent longer here than in the walk, with the clock never read,
        # which is how a trace that had already stopped its walk still ran past
        # the budget it was supposed to respect.
        # Decoding is the cost centre on a busy window: a case can read 100% of
        # its blocks and still show an empty graph because the budget ran out
        # inside this loop. When the list is long the largest transfers are
        # decoded first, so a cut leaves the money that moved rather than the
        # first few hundred rows in block order. The events are put back in block
        # order below, so nothing downstream can tell the difference.
        raw_logs = list(ingestion_result.raw_logs)
        if len(raw_logs) > DECODE_PRIORITY_THRESHOLD:
            raw_logs.sort(key=lambda log: _decode_priority(log, request.target))
        # Every log needs its block's timestamp and its token's name and
        # decimals, and asking for them one at a time inside this loop was 45 of
        # one trace's 67 seconds. They are fetched once, in batches, before the
        # loop starts; the loop then reads from the caches it always used, and a
        # provider that refuses a batch leaves the serial path to do the work.
        prefetch_blocks = getattr(client, "prefetch_block_timestamps", None)
        prefetch_tokens = getattr(client, "prefetch_token_metadata", None)
        if prefetch_blocks is not None:
            blocks = []
            for raw_log in raw_logs:
                try:
                    blocks.append(int(raw_log["blockNumber"]))
                except (KeyError, TypeError, ValueError):
                    continue
            prefetch_blocks(blocks)
        if prefetch_tokens is not None:
            tokens = [raw_log.get("address") for raw_log in raw_logs if raw_log.get("address")]
            prefetch_tokens(tokens)

        decode_stopped_at = 0
        for position, raw_log in enumerate(raw_logs):
            if budget is not None and budget.expired:
                decode_stopped_at = position
                budget.stopped_reason = budget.stopped_reason or "time"
                budget.stopped_note = budget.stopped_note or (
                    f"the trace stopped at its {int(budget.seconds)}-second budget while decoding transfers: "
                    f"{position:,} of {len(raw_logs):,} logs were decoded and the rest were not. The largest "
                    "transfers were decoded first, so what is missing is the smaller ones"
                    if len(raw_logs) > DECODE_PRIORITY_THRESHOLD
                    else f"the trace stopped at its {int(budget.seconds)}-second budget while decoding transfers: "
                    f"{position:,} of {len(raw_logs):,} logs were decoded and the rest were not"
                )
                warnings.append(budget.stopped_note)
                break
            try:
                block_timestamp = client.get_block_timestamp(int(raw_log["blockNumber"]))
                token_metadata = client.get_token_metadata(raw_log["address"])
                explicit_abi = self._safe_contract_abi(request.chain, raw_log["address"], warnings)
                decoded_event = self.decoder.decode(
                    raw_log,
                    token_metadata=token_metadata,
                    block_timestamp=block_timestamp,
                    explicit_abi=explicit_abi,
                    codec=client.address_codec,
                )
                if self._within_timeline(request, decoded_event.block_timestamp):
                    decoded_events.append(decoded_event)
            except DecodeError as exc:
                if len(warnings) < 25:
                    warnings.append(f"decode skipped at log {raw_log.get('transactionHash')}:{raw_log.get('logIndex')}: {exc.message}")

        if len(decoded_events) > 1:
            # Decoded in value order when the list was long; the graph, the trail
            # and the rules read a window in block order.
            decoded_events.sort(key=lambda event: (event.block_number, event.log_index))
        # A native row is a transfer like any other from here on: it has an
        # amount, a sender, a recipient and a block, so the graph, the rules, the
        # features and the report read it with no special case. What stays
        # different is its asset standard, which is what keeps it from being read
        # as a token transfer.
        native_events = [
            event
            for event in ingestion_result.native_events
            if self._within_timeline(request, event.block_timestamp)
        ]
        decoded_events.extend(native_events)
        # One gate before anything reads the list: the graph, the rules, the
        # totals, the trail and every sentence in the report are arithmetic over
        # these rows, and a row that is not a movement must not reach any of
        # them. Each exclusion is counted and named in the payload rather than
        # dropped quietly, so a reader can see what was left out.
        admission = admit(decoded_events)
        decoded_events = admission.events
        warnings.extend(admission.notes)
        self.admission = admission
        # Kept for scripts/value_coverage.py, which measures what share of a case's
        # moved value these events carry. Read-only, and nothing in the pipeline
        # depends on it.
        self.last_decoded_events = list(decoded_events)

        stages.mark("decode")
        graph = self.graph_factory.build(decoded_events, max_depth=request.max_depth)
        stages.mark("graph")
        if decode_stopped_at and not ingestion_result.stopped_reason:
            ingestion_result.stopped_reason = "time"
            ingestion_result.stopped_note = budget.stopped_note if budget is not None else ""
        coverage = build_coverage(ingestion_result, decoded_events, root=request.target)
        # The window is a duration; the detectors compare block numbers. This is
        # the one place the conversion happens, so every rule and every feature
        # sees the same window on the same chain.
        window_blocks, window_capped = window_blocks_for(request.chain, request.narrow_window_seconds)
        if window_capped:
            warnings.append(
                f"The {request.narrow_window_seconds:g}s window is {window_blocks} blocks on "
                f"{request.chain}, which is the cap; a wider window would not be searched."
            )
        partial_wallets = frozenset(
            str(item.address).lower() for item in coverage.truncated if getattr(item, "address", None)
        )
        # The wallet the case starts from, and the one asset the case is reported
        # in. It is decided once and handed to both the conservation check and the
        # trail: two parts of one case naming different units is how a reader
        # stops trusting both.
        trail_root = (
            client.normalize_address(request.target) if request.target_type == "address" else request.target
        )
        trail_token = asset_display_name(dominant_token(decoded_events, root=trail_root), decoded_events)
        conservation = self._conservation(
            client, ingestion_result, decoded_events, request, token_symbol=trail_token
        )
        trail = build_trail(
            decoded_events,
            root=trail_root,
            max_hops=max(1, min(request.max_depth, 4)),
            dust_threshold=DEFAULT_DUST_THRESHOLD,
            token_symbol=trail_token,
        )
        warnings.extend(_coverage_warnings(coverage, conservation))
        feature_result = self.feature_store.analyze(
            graph,
            decoded_events,
            narrow_block_window=window_blocks,
            thresholds=request.thresholds,
            partial_wallets=partial_wallets,
            root=(
                client.normalize_address(request.target)
                if request.target_type == "address"
                else request.target
            ),
        )
        anomalies = feature_result.findings
        finding_counts = Counter(f"{finding.type}:{finding.severity}" for finding in anomalies)
        if anomalies:
            logger.info(
                "forensic_findings_generated",
                extra={
                    "finding_total": len(anomalies),
                    "finding_counts": dict(finding_counts),
                    "feature_schema_version": feature_result.schema_version,
                },
            )
        stages.mark("features")
        report = self.report_builder.build(
            graph,
            decoded_events,
            anomalies,
            profile=request.analysis_profile,
            root_target=request.target,
            partial_wallets=partial_wallets,
            coverage=coverage,
            ranking_available=ranking_supported(request.chain),
            model_installed=MODEL_INSTALLED,
            exchange_addresses=frozenset(self.exchange_registry.addresses(request.chain)),
            profile_chosen=request.profile_chosen,
        )
        # The unit the canvas cannot print: composed here, where the token's name
        # and its contract are both known, and carried to the page and the export.
        amount_unit_name, amount_unit_line = amount_unit_line_for(decoded_events)
        metadata = AnalysisMetadata(
            chain=request.chain,
            target=request.target,
            target_type=request.target_type,
            analysis_profile=request.analysis_profile,
            from_block=ingestion_result.from_block,
            to_block=ingestion_result.to_block,
            # The request as it arrived. `request` is rewritten when the window
            # is cut, so reading it here reported the cut value as the request:
            # a 368-block ask showed up as 200 and a reader could not tell that
            # anything had been left out.
            requested_from_block=requested_from_block,
            requested_to_block=requested_to_block,
            exclusions=dict(admission.excluded),
            excluded_transfers=list(admission.rows),
            graph_excluded_note=admission.summary(),
            graph_dust_note=graph_dust_note_for(
                getattr(trail, "dust_count", 0),
                amount_unit_name,
                getattr(trail, "dust_threshold", None),
            ),
            build=BUILD_ID or None,
            max_depth=min(request.max_depth, 4),
            raw_log_count=len(ingestion_result.raw_logs),
            decoded_event_count=len(decoded_events),
            native_transfer_count=len(native_events),
            graph_node_count=graph.number_of_nodes(),
            graph_link_count=graph.number_of_edges(),
            full_graph_node_count=graph.number_of_nodes(),
            full_graph_link_count=graph.number_of_edges(),
            amount_unit_name=amount_unit_name,
            amount_unit_line=amount_unit_line,
            cache_status="miss" if self.settings.cache_enabled and request.use_cache else "disabled",
            stage_seconds=dict(stages.stages),
            provider_calls=call_meter.snapshot(),
            timeline_start_at=request.incident_started_at,
            timeline_end_at=request.complaint_received_at,
            feature_schema_version=feature_result.schema_version,
            feature_count=len(feature_result.wallet_features),
            warnings=warnings,
            coverage=coverage,
        )
        # Attribution is read before the payload is built, so the value-ordered
        # list and the drawn graph name a wallet the same way the ranking does.
        annotate_candidates(report.ranked_dispersal_candidates, self.exchange_registry, request.chain)
        annotate_graph(graph, self.exchange_registry, request.chain)
        stages.mark("report")
        payload = self.serializer.serialize(graph, anomalies=anomalies, report=report, metadata=metadata)
        stages.mark("serialize")
        payload.coverage = coverage
        payload.conservation = conservation
        payload.trail = trail
        payload.wallet_features = feature_result.wallet_features
        payload.rule_outcomes = feature_result.rule_outcomes
        payload.value_read = value_read_rows(decoded_events)
        if self.ml_risk is None:
            # A build with no model still finds the exit hop, because that is a
            # reading of the transfers rather than a judgement about a wallet.
            codec = codec_for_family(get_chain_config(request.chain).family)
            payload.ml_risk = unranked_assessment(
                request.chain,
                exit_hop=resolve_exit_hop(
                    decoded_events,
                    target=request.target,
                    exchange_addresses=self.exchange_registry.addresses(request.chain),
                    protocol_addresses={
                        role.address
                        for role in report.protocol_roles
                        if role.role in {"swap_router_candidate", "liquidity_pool_candidate"}
                    },
                    burn_addresses=codec.burn_addresses,
                ),
            )
        else:
            payload.ml_risk = self.ml_risk.assess(
                graph,
                decoded_events,
                anomalies,
                target=request.target,
                profile=request.analysis_profile,
                exchange_addresses=self.exchange_registry.addresses(request.chain),
                protocol_addresses={
                    role.address
                    for role in report.protocol_roles
                    if role.role in {"swap_router_candidate", "liquidity_pool_candidate"}
                },
                narrow_block_window=window_blocks,
                chain=request.chain,
                # Marked with this case's subject, on a copy: the extra read an
                # empty root answer earns is spent on this case's address and no
                # other, and two cases traced at once cannot mark each other's.
                history_provider=self.wallet_history.with_root(request.target),
                # Widening asks a second provider for the history of up to 25 wallets,
                # two pages each. On a case that has already spent its budget that is
                # another minute of the slot for a ranking nobody will see, so it is
                # skipped and said so rather than run past the deadline.
                widen_limit=(
                    0
                    if budget is not None and budget.remaining() < 20
                    else self.settings.ml_history_wallets
                ),
                partial_addresses=frozenset(ingestion_result.native_cut_addresses),
            )
        if payload.ml_risk is not None and payload.ml_risk.exit_hop is not None:
            payload.ml_risk.exit_hop.address = hop_in_graph_spelling(
                graph, payload.ml_risk.exit_hop.address
            )
        stages.mark("ml")
        if budget is not None and budget.remaining() < 20 and self.settings.ml_history_wallets:
            warnings.append(
                "the history widening was skipped: the trace reached this point with less than 20 seconds left, "
                "so the ranking is built from the first-hop features only"
            )
        if payload.ml_risk:
            # The ranking stays exactly as it was: the label sits beside it, and a
            # wallet a source names reads as what it is rather than only as a score.
            annotate_assessment(payload.ml_risk, self.exchange_registry, request.chain)
            if not payload.ml_risk.ranking:
                # The actions were written before the assessment existed, so they
                # point at a ranking on the chain's reputation alone. A case that
                # produced none must not be told to read one, and a build with no
                # model at all says that instead of blaming the chain.
                actions = point_away_from_a_missing_ranking(payload.report.recommended_actions)
                if not MODEL_INSTALLED:
                    actions = [
                        action.replace(CASE_NOT_RANKED_POINTER, MODEL_NOT_INSTALLED_POINTER)
                        if CASE_NOT_RANKED_POINTER in action
                        else action
                        for action in actions
                    ]
                payload.report.recommended_actions = actions
            else:
                # Two rows printing the same score at four decimals are a band,
                # and "open the top of the ranking" then sends a reader to a
                # tie-break. The instruction says so and points at the findings.
                band_sentence = one_band_sentence([row.band for row in payload.ml_risk.ranking])
                if band_sentence:
                    payload.report.recommended_actions = list(payload.report.recommended_actions) + [band_sentence]
                top = [round(float(row.score), 4) for row in payload.ml_risk.ranking[:2]]
                if len(top) == 2 and top[0] == top[1]:
                    payload.report.recommended_actions = point_away_from_an_indistinct_ranking(
                        payload.report.recommended_actions
                    )
            # "N wallets ranked downstream of the exit hop" is the ranking
            # service's sentence, and on the documented Ethereum case it was
            # false: four of the five were paid by the traced wallet directly and
            # the exit hop passed a fraction on. Rewritten here from the graph the
            # payload carries, so the note describes the payload it is attached to.
            if payload.ml_risk and payload.ml_risk.ranking and payload.ml_risk.note:
                payload.ml_risk.note = where_the_ranked_wallets_sit(
                    payload.ml_risk.note,
                    nodes=payload.nodes,
                    links=payload.links,
                    root=request.target,
                    exit_hop=str(payload.ml_risk.exit_hop.address) if payload.ml_risk.exit_hop else "",
                    ranking=payload.ml_risk.ranking,
                )
            # How the root's own history was read, when it was read at all. An
            # empty answer from the first source is not evidence that the subject
            # was quiet, and the sentence says which source answered instead.
            root_note = self.wallet_history.root_read_note(request.target, request.chain)
            if root_note:
                report.highlights.insert(0, root_note)
            for line in reversed(attribution_highlights(payload.ml_risk, self.exchange_registry, request.chain)):
                report.highlights.insert(0, line)
        # The paragraph is written from the exit hop, so it is written after the
        # assessment has found one and labelled it. Built above this line it read
        # an ml_risk that was still None, took the no-exit-hop branch on every
        # case, and told a complainant their money was at an exchange when the
        # page beside it showed an ordinary wallet - the sentence that sends a
        # freeze request to the wrong party.
        exit_hop_address = (
            str(payload.ml_risk.exit_hop.address).lower() if payload.ml_risk and payload.ml_risk.exit_hop else ""
        )
        exit_hop_held = bool(exit_hop_address) and any(
            str(node.id).lower() == exit_hop_address and float(node.total_out or 0.0) == 0.0
            for node in payload.nodes
        )
        payload.report.plain_summary = build_plain_summary(
            exit_hop_held=exit_hop_held,
            exit_hop=(payload.ml_risk.exit_hop if payload.ml_risk else None),
            trail=trail,
            has_events=bool(decoded_events),
            token_symbol=trail_token,
            protocol_addresses=frozenset(
                role.address
                for role in payload.report.protocol_roles
                if role.role in {"swap_router_candidate", "liquidity_pool_candidate"}
            ),
        )
        if payload.ml_risk and payload.ml_risk.structural_order:
            # A case the model cannot score still has an order, and the reader has
            # to be told which of the two they are looking at before they read it.
            order = payload.ml_risk.structural_order
            lead = order[0]
            line = (
                f"Wallets are in a structural order, not a model score. First is {lead.address}: "
                f"{lead.justification[0].lower()}{lead.justification[1:]}"
            )
            if any(row.role == "funded_the_case" for row in order):
                line += (
                    " The wallets that only paid into the case come last: a pool that lost money is a source "
                    "of the funds, not a suspect."
                )
            report.highlights.insert(0, line)
        if payload.ml_risk and payload.ml_risk.exit_hop:
            report.highlights.insert(
                0,
                exit_hop_highlight(
                    payload.ml_risk.exit_hop,
                    ranking_available=ranking_supported(request.chain),
                    native=str(payload.ml_risk.exit_hop.asset_standard or "").upper() == "NATIVE",
                    events=decoded_events,
                    target=request.target,
                    dominant=trail_token,
                ),
            )
        if self.settings.cache_enabled and request.use_cache:
            self.cache.set(request, payload, provider_fingerprint=fingerprint)
        if get_chain_config(request.chain).family == "tron":
            logger.info(
                "tron_credits_spent",
                extra={"chain": request.chain, "credits": credits_spent()},
            )
        stages.mark("tail")
        # The payload is built before the report, the export and the scoring are
        # finished, so a snapshot taken there leaves the last third of the trace
        # outside every stage and unaccounted for. Written once more here, at the
        # end, so the numbers add up to the wall clock.
        payload.metadata.stage_seconds = dict(stages.stages)
        payload.metadata.provider_calls = call_meter.snapshot()
        stages.log(request.target, request.chain)
        return payload

    def _conservation(
        self,
        client: Any,
        ingestion_result: Any,
        decoded_events: list[DecodedTransferEvent],
        request: AnalyzeRequest,
        *,
        token_symbol: str | None = None,
    ) -> Any:
        """Per-wallet conservation, with opening balances where they were asked for.

        The derivation is opt-in: it costs a page-through per wallet on TRON and
        no rule, score or page element reads the result, so by default the
        report says the opening balance is not available. When it is enabled,
        only wallets whose visible outflow runs past their visible inflow get a
        lookup, so a wide trace does not turn into one API call per wallet.
        """

        flows = wallet_flows(decoded_events)
        needing = wallets_needing_opening_balance(flows)
        limit = int(getattr(self.settings, "tron_balance_lookup_limit", 0))
        enabled = bool(getattr(self.settings, "balance_lookup_enabled", False))
        balances: dict[str, Any] = {}
        family = get_chain_config(request.chain).family
        contract = _dominant_contract(decoded_events)
        if needing and enabled and family == "tron" and contract is not None and limit > 0:
            for address in needing[:limit]:
                try:
                    point = client.balance_at_block(address, contract, ingestion_result.from_block)
                except AnalyzerError as exc:
                    logger.info("balance_lookup_failed", extra={"address": address, "error": exc.message})
                    continue
                except Exception as exc:  # a balance read must never break a trace
                    logger.info("balance_lookup_failed", extra={"address": address, "error": str(exc)})
                    continue
                if point is not None:
                    balances[address] = point
        truncated = {getattr(item, "address", "") for item in ingestion_result.truncations}
        return build_conservation(
            decoded_events,
            balances=balances,
            window_start_block=ingestion_result.from_block,
            window_end_block=ingestion_result.to_block,
            window_ends_at_head=ingestion_result.to_block_is_head,
            balance_lookup_limit=limit if family == "tron" else 0,
            incomplete_wallets=truncated,
            token_symbol=token_symbol,
        )

    def _safe_contract_abi(self, chain: str, contract_address: str, warnings: list[str]) -> list[dict] | None:
        if get_chain_config(chain).family != "evm":
            # TRC-20 has no verified-source lookup in this app, and the Transfer
            # signature is enough to decode USDT, so there is nothing to fetch.
            return None
        try:
            return self.etherscan_for(chain).get_contract_abi(contract_address)
        except AnalyzerError as exc:
            warning = f"ABI lookup skipped for {contract_address}: {exc.message}"
            if warning not in warnings and len(warnings) < 25:
                warnings.append(warning)
            return None

    @staticmethod
    def _within_timeline(request: AnalyzeRequest, block_timestamp: int) -> bool:
        start = request.incident_started_at
        end = request.complaint_received_at
        if start is None and end is not None:
            start = end - timedelta(hours=48)
        if start is None and end is None:
            return True
        timestamp = datetime.fromtimestamp(block_timestamp, tz=timezone.utc)
        start = PipelineDateTime.normalize(start) if start is not None else None
        end = PipelineDateTime.normalize(end) if end is not None else None
        if start is not None and timestamp < start:
            return False
        if end is not None and timestamp > end:
            return False
        return True


class PipelineDateTime:
    @staticmethod
    def normalize(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def _dominant_contract(events: list[DecodedTransferEvent]) -> str | None:
    """The token contract carrying most of the value, for balance lookups."""

    symbol = dominant_token(events)
    if symbol is None:
        return None
    totals: dict[str, float] = {}
    for event in events:
        if event.token_symbol != symbol:
            continue
        totals[event.contract_address] = totals.get(event.contract_address, 0.0) + event.amount
    if not totals:
        return None
    return max(totals.items(), key=lambda item: item[1])[0]


def _coverage_warnings(coverage: Any, conservation: Any) -> list[str]:
    warnings: list[str] = []
    if coverage is not None and coverage.inflow_from_unqueried_share >= 0.05:
        warnings.append(
            f"{coverage.inflow_from_unqueried_share:.1%} of the root's inflow comes from "
            f"{count(coverage.wallets_not_queried, 'wallet')} that "
            f"{agree(coverage.wallets_not_queried, 'was', 'were')} never fetched, so that part of the case has no "
            "provenance. Raise the trace depth or narrow the window to see it."
        )
    if conservation is None:
        return warnings
    if conservation.wallets_needing_opening_balance and not conservation.balance_lookups:
        warnings.append(
            # The quantity is named: the report has another sentence about wallets
            # whose outflow exceeds their inflow, counted over a different set, and
            # two "5 wallets" lines that agree today by coincidence are a trap.
            f"{count(conservation.wallets_needing_opening_balance, 'wallet')} "
            f"{agree(conservation.wallets_needing_opening_balance, 'shows', 'show')} more outflow than visible "
            "inflow in the transfers read, with no opening balance to explain the difference. "
            "Opening balances are not available on this chain, so "
            f"{agree(conservation.wallets_needing_opening_balance, 'its', 'their')} conservation is unknown rather than broken."
        )
    if conservation.unexplained_wallets:
        warnings.append(
            f"{count(len(conservation.unexplained_wallets), 'wallet')} still "
            f"{agree(len(conservation.unexplained_wallets), 'moves', 'move')} more value out than "
            f"{agree(len(conservation.unexplained_wallets), 'its', 'their')} opening balance "
            "plus inflow explains after the balance lookup: " + ", ".join(conservation.unexplained_wallets[:5])
        )
    return warnings
