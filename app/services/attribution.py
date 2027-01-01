"""Forward attribution by time plus adjacency.

Amount cannot link an inflow to an outflow on real data. On the case this was
built against, 67.7% of transfers shared 84 distinct amounts and every outflow
at the main consolidation hub had a median of 48 equally valid amount matches,
so a matcher keyed on amount produces a fan of guesses rather than a trail.

What did separate cleanly was timing and adjacency:

* a peel - 150.00 USDT leaving 156 seconds after it arrived, to a wallet with a
  single transaction;
* dust pairing - ten transfers of 3.07 to 4.79 USDT to one address, each 0 to 3
  seconds from a large payout, ten out of ten, where the amounts were within 1%
  of each other and collided with 65 other transfers in the case.

So the linking rule here is: a payout is attributed to the inflow that most
recently preceded it at the same wallet, with amount used only as a filter to
prefer a funder big enough to cover it. Dust runs in its own pass so it cannot
drown the main trail, and it is reported as links rather than value.

The trail is a description of where value went, not a verdict. Every hop
carries the transaction that proves the step and the lag that justifies the
link, so a reader can check the reasoning one hop at a time.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from app.models.schemas import DecodedTransferEvent, DustLink, TrailHop, TrailOtherOutflow, TrailReport

#: Transfers below this value go to the dust pass instead of the main trail.
DEFAULT_DUST_THRESHOLD = 10.0

#: A transfer is noise when it is small on both measures: a tiny share of the
#: asset's largest single transfer in the case, and a tiny share of everything of
#: that asset the case moved. One measure alone is wrong in both directions. A
#: flat threshold in token units is meaningful only for a stablecoin: ten units
#: is ten dollars of USDT and tens of thousands of dollars of WETH. And a share
#: of the largest transfer alone calls a real second payment dust - the Phemex
#: theft moved 6,908,632.41 TRX and then 4,840.02 TRX, and 4,840 is 0.07% of the
#: first while being the second leg of the theft.
DUST_SHARE_OF_LARGEST = 0.001
DUST_SHARE_OF_TOTAL = 0.0001
#: The largest transfers are never dust, whatever the percentages say. A case
#: shaped unlike anything measured here must still show the legs that carried
#: its value.
DUST_TOP_BY_VALUE = 5
#: How many transfers have to clear the dust line before that guarantee applies.
DUST_GUARD_MIN_TRANSFERS = 10
#: Symbols whose unit is close enough to a dollar for an absolute floor to mean
#: something. Anything not named here gets the relative rule only.
STABLECOIN_SYMBOLS = frozenset(
    {"USDT", "USDC", "DAI", "TUSD", "BUSD", "FDUSD", "USDD", "PYUSD", "USDP", "GUSD", "USDE"}
)
STABLECOIN_DUST_FLOOR = 10.0
#: A payout this soon after its funding inflow is a peel candidate.
DEFAULT_PEEL_LAG_SECONDS = 600
#: A payout within this share of its funder's amount is covered by it.
DEFAULT_AMOUNT_TOLERANCE = 0.05
#: How close a dust transfer has to be to a large payout to tag its recipient.
DEFAULT_ADJACENCY_SECONDS = 10
#: A recipient with no more transfers than this is "fresh" - one in, one out.
FRESH_RECIPIENT_TRANSFERS = 2


def dust_keys(steps: list["_Step"]) -> set[tuple[str, int]]:
    """Which transfers in this case are dust, by (tx hash, log index).

    Both conditions have to hold: a transfer that is small next to the largest
    one but still a real share of the case is a second leg, and a transfer that
    is small next to the case total but close to the largest one is a payment.
    The top few by value are excluded from dust outright.
    """

    if not steps:
        return set()
    amounts = [step.amount for step in steps]
    largest = max(amounts)
    total = sum(amounts)
    if largest <= 0:
        return set()
    cutoff = min(largest * DUST_SHARE_OF_LARGEST, total * DUST_SHARE_OF_TOTAL)
    symbol = steps[0].token_symbol or ""
    if symbol.upper() in STABLECOIN_SYMBOLS:
        cutoff = max(cutoff, STABLECOIN_DUST_FLOOR)
    if cutoff <= 0:
        return set()
    # The top few by value are never dust, so a case shaped unlike anything
    # measured here still shows the legs that carried its value. The guard only
    # applies once the case has a value distribution to speak of: in a window of
    # ten dustings and one payout, the "top five" are four of the dustings, and
    # protecting them would put the airdrop back on the main trail.
    above = [step for step in steps if step.amount >= cutoff]
    protected: set[tuple[str, int]] = set()
    if len(above) >= DUST_GUARD_MIN_TRANSFERS:
        ranked = sorted(steps, key=lambda step: step.amount, reverse=True)
        protected = {(step.tx_hash, step.log_index) for step in ranked[:DUST_TOP_BY_VALUE]}
    return {
        (step.tx_hash, step.log_index)
        for step in steps
        if step.amount < cutoff and (step.tx_hash, step.log_index) not in protected
    }


@dataclass(frozen=True)
class _Step:
    tx_hash: str
    from_address: str
    to_address: str
    amount: float
    token_symbol: str
    block_number: int
    timestamp: int | None
    log_index: int


def _steps(events: Iterable[DecodedTransferEvent], token_symbol: str | None) -> list[_Step]:
    steps = [
        _Step(
            tx_hash=event.tx_hash,
            from_address=event.from_address,
            to_address=event.to_address,
            amount=event.amount,
            token_symbol=event.token_symbol,
            block_number=event.block_number,
            timestamp=event.block_timestamp,
            log_index=event.log_index,
        )
        for event in events
        if token_symbol is None or event.token_symbol == token_symbol
    ]
    return sorted(steps, key=lambda step: (step.timestamp or 0, step.block_number, step.log_index))


def _gross_flow_note(case_value: float, root_outflow: float) -> list[str]:
    """A sentence when the case's transfers carry far more than the root sent.

    ``case_value`` sums every transfer of the followed token, so value that cycles
    back through the case is counted again on the way in. Euler's window carries
    twice the loss that way, and a share computed against the gross reads as half
    of what it is. The number stays - it is what the trace read - but the reader
    is told why it can exceed the money at stake.
    """

    if root_outflow <= 0 or case_value <= root_outflow * 1.5:
        return []
    return [
        f"The transfers in this case carry {case_value:,.4f}, which is more than the "
        f"{root_outflow:,.4f} that left the traced wallet: value that cycles back through the case is counted "
        "again on the way in, so a share measured against the total understates it."
    ]


def _dust_note(dust_outflow: float) -> list[str]:
    """A sentence when part of what left the root was below the dust threshold."""

    if dust_outflow <= 0:
        return []
    return [
        f"{dust_outflow:,.4f} of what left the traced wallet is below the dust threshold, so it is not followed: "
        "the share placed on the trail is measured against everything that left, including it."
    ]


def build_trail(
    events: Iterable[DecodedTransferEvent],
    *,
    root: str,
    max_hops: int = 3,
    dust_threshold: float = DEFAULT_DUST_THRESHOLD,
    peel_lag_seconds: int = DEFAULT_PEEL_LAG_SECONDS,
    amount_tolerance: float = DEFAULT_AMOUNT_TOLERANCE,
    adjacency_seconds: int = DEFAULT_ADJACENCY_SECONDS,
    token_symbol: str | None = None,
) -> TrailReport:
    """Walk forward from ``root``, one depth level at a time."""

    # Materialised once: the walk needs the same list twice, once for the token
    # it follows and once for what left the root in the tokens it does not.
    events = list(events)
    steps = _steps(events, token_symbol)
    out_by: dict[str, list[_Step]] = defaultdict(list)
    in_by: dict[str, list[_Step]] = defaultdict(list)
    degree: dict[str, int] = defaultdict(int)
    for step in steps:
        out_by[step.from_address].append(step)
        in_by[step.to_address].append(step)
        degree[step.from_address] += 1
        degree[step.to_address] += 1

    case_value = sum(step.amount for step in steps)
    # One rule for the whole case, computed from the case's own numbers: no
    # price feed, no per-token table, and the same answer every time the same
    # case is read.
    dust = dust_keys(steps)
    hops: list[TrailHop] = []
    dust_links: list[DustLink] = []
    unattributed = 0
    visited = {root}
    frontier = [root]
    # What each wallet received from the trail itself. A wallet that moves a
    # million through its own business cannot be credited with all of it just
    # because the trail passed through it: only the value that arrived from the
    # trail counts, which is why the payout is capped by this budget.
    budget: dict[str, float] = defaultdict(float)
    dust_outflow = 0.0
    for step in out_by.get(root, []):
        if (step.tx_hash, step.log_index) not in dust:
            budget[root] += step.amount
        else:
            dust_outflow += step.amount
    root_outflow = budget[root]
    # The walk ignores dust on purpose - a dusting is not a transfer of the case's
    # value - but a share of the root's outflow has to divide by everything that
    # left it, or a root whose transfers were mostly dust reports a share above 1.
    root_outflow_all = root_outflow + dust_outflow
    attributed_by_depth: dict[int, float] = defaultdict(float)

    for depth in range(1, max_hops + 1):
        next_frontier: list[str] = []
        for wallet in frontier:
            payouts = [
                step for step in out_by.get(wallet, []) if (step.tx_hash, step.log_index) not in dust
            ]
            payouts.sort(key=lambda step: (step.timestamp or 0, step.log_index))
            inflows = sorted(in_by.get(wallet, []), key=lambda step: (step.timestamp or 0, step.log_index))
            remaining = budget.get(wallet, 0.0)
            for payout in payouts:
                funder = _funder_for(payout, inflows, amount_tolerance)
                lag = (
                    payout.timestamp - funder.timestamp
                    if funder is not None and payout.timestamp is not None and funder.timestamp is not None
                    else None
                )
                recipient_transfers = degree.get(payout.to_address, 0)
                fresh = recipient_transfers <= FRESH_RECIPIENT_TRANSFERS
                if funder is None:
                    method = "direct"
                    unattributed += 1
                elif lag is not None and lag <= peel_lag_seconds and fresh:
                    method = "time_adjacent_peel"
                else:
                    method = "time_fifo"
                attributed = min(payout.amount, remaining) if remaining > 0 else 0.0
                remaining -= attributed
                attributed_by_depth[depth] += attributed
                budget[payout.to_address] += attributed
                hops.append(
                    TrailHop(
                        depth=depth,
                        from_address=payout.from_address,
                        to_address=payout.to_address,
                        amount=payout.amount,
                        attributed_amount=round(attributed, 6),
                        token_symbol=payout.token_symbol,
                        tx_hash=payout.tx_hash,
                        block_number=payout.block_number,
                        timestamp=payout.timestamp,
                        lag_seconds=None if lag is None else max(0, lag),
                        method=method,
                        recipient_transfer_count=recipient_transfers,
                        recipient_fresh=fresh,
                    )
                )
                if payout.to_address not in visited:
                    next_frontier.append(payout.to_address)
            dust_links.extend(
                _dust_links_for(wallet, out_by.get(wallet, []), payouts, dust, adjacency_seconds)
            )
        visited.update(next_frontier)
        frontier = next_frontier
        if not frontier:
            break

    value_on_trail = sum(hop.amount for hop in hops)
    deepest = max(attributed_by_depth) if attributed_by_depth else 0
    attributed_value = attributed_by_depth.get(deepest, 0.0)
    notes: list[str] = []
    if unattributed:
        notes.append(
            f"{unattributed} payout(s) had no earlier inflow at the same wallet, so they are on the trail "
            "without a funding link; that is what a balance held before the window looks like."
        )
    if dust_links:
        notes.append(
            f"{len(dust_links)} dust transfer(s) landed within {adjacency_seconds}s of a large payout from the "
            "same wallet. They carry no value worth tracing, but they tie the tagged address to that payout."
        )
    if deepest > 1:
        notes.append(
            f"{attributed_value:,.2f} of the {root_outflow:,.2f} that left the root is placed on a specific "
            f"transfer {deepest} hop(s) out; the rest stops at an earlier hop or is still in a wallet."
        )
    others: dict[tuple[str | None, str | None], dict[str, float]] = {}
    for event in events:
        if event.from_address != root:
            continue
        if token_symbol is not None and event.token_symbol == token_symbol:
            continue
        row = others.setdefault((event.token_symbol, event.asset_standard), {"count": 0.0, "amount": 0.0})
        row["count"] += 1
        row["amount"] += event.amount

    return TrailReport(
        root=root,
        token_symbol=token_symbol,
        other_outflows=[
            TrailOtherOutflow(
                token_symbol=symbol,
                asset_standard=standard,
                transfer_count=int(values["count"]),
                total_amount=round(values["amount"], 6),
            )
            for (symbol, standard), values in sorted(
                others.items(), key=lambda item: item[1]["count"], reverse=True
            )
        ],
        max_hops=max_hops,
        hops=hops,
        dust_links=dust_links,
        wallets_on_trail=len({hop.from_address for hop in hops} | {hop.to_address for hop in hops}),
        value_on_trail=round(value_on_trail, 6),
        root_outflow=round(root_outflow, 6),
        attributed_value=round(attributed_value, 6),
        attributed_depth=deepest,
        attributed_share_of_root=(
            round(min(1.0, attributed_value / root_outflow_all), 6) if root_outflow_all else 0.0
        ),
        case_value=round(case_value, 6),
        value_share=round(min(1.0, attributed_value / case_value), 6) if case_value else 0.0,
        # The largest amount this rule called dust, so a reader can see where
        # the line actually fell on this case instead of being told "below 10".
        dust_count=len(dust),
        dust_threshold=max(
            (step.amount for step in steps if (step.tx_hash, step.log_index) in dust), default=0.0
        ),
        unattributed_outflows=unattributed,
        # The sentence compares the case's gross to what left the wallet, and the
        # table beside it prints everything that left, dust included. Quoting the
        # dust-excluded figure here made the two disagree by the dust: the Swerve
        # file said 7,018,307.33 over a table whose USDC out was 7,018,325.30.
        notes=notes + _gross_flow_note(case_value, root_outflow_all) + _dust_note(dust_outflow),
    )


def _funder_for(payout: _Step, inflows: list[_Step], tolerance: float) -> _Step | None:
    """The latest inflow before this payout, preferring one big enough to fund it.

    Amount is a filter, not a key: a funder only has to cover the payout, and
    when none does, the latest earlier inflow is still the best available
    explanation of where the value came from.
    """

    if payout.timestamp is None:
        return None
    covered: _Step | None = None
    latest: _Step | None = None
    for inflow in inflows:
        if inflow.timestamp is None or inflow.timestamp > payout.timestamp:
            continue
        latest = inflow
        if inflow.amount * (1.0 + tolerance) >= payout.amount:
            covered = inflow
    return covered if covered is not None else latest


def _dust_links_for(
    wallet: str,
    outflows: list[_Step],
    payouts: list[_Step],
    dust: set[tuple[str, int]],
    adjacency_seconds: int,
) -> list[DustLink]:
    """Dust transfers that sit seconds from a large payout from the same wallet."""

    dust_rows = [
        step
        for step in outflows
        if (step.tx_hash, step.log_index) in dust and step.timestamp is not None
    ]
    if not dust_rows or not payouts:
        return []
    links: list[DustLink] = []
    for step in dust_rows:
        nearest = min(
            payouts,
            key=lambda payout: abs((payout.timestamp or 0) - (step.timestamp or 0)),
            default=None,
        )
        if nearest is None or nearest.timestamp is None:
            continue
        lag = abs(nearest.timestamp - (step.timestamp or 0))
        if lag > adjacency_seconds:
            continue
        links.append(
            DustLink(
                from_address=wallet,
                tagged_address=step.to_address,
                dust_amount=step.amount,
                anchor_amount=nearest.amount,
                anchor_tx_hash=nearest.tx_hash,
                lag_seconds=lag,
            )
        )
    return links
