"""Per-wallet conservation, as a coverage check on a trace.

Conservation answers one question: do the transfers we fetched explain the
value that moved through this wallet? It is deliberately not a finding. A
wallet that passes value through and a wallet that looks like it creates money
both read the same from transfer lists alone, because the second wallet may
simply have been holding a balance before the window opened.

The real case that motivated this module is the example: one wallet read 604%
outflow against its visible inflow, which looks like fabrication until you ask
what its balance was when the window started. A balance-at-window-start lookup
turns that 604% into an ordinary pass-through, and a wallet whose flow still
cannot be explained after the lookup is reported as unexplained rather than
scored.

Where a balance cannot be read at all, the wallet is marked
``balance_method="not_available"`` and the report says so instead of guessing.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable

from app.models.schemas import ConservationReport, DecodedTransferEvent, WalletConservation

#: How far past its visible inflow a wallet's outflow may run before the
#: difference is worth a balance lookup. Half a percent covers rounding.
DEFAULT_TOLERANCE = 0.005


@dataclass
class WalletFlow:
    address: str
    token_symbol: str
    inflow: float = 0.0
    outflow: float = 0.0
    in_count: int = 0
    out_count: int = 0


def display_name(symbol: str | None, name: str | None) -> str:
    """The one rule for naming an asset: a real symbol, else the contract's own name.

    The placeholder a decoder gives a contract with no symbol() is a debugging
    handle, not a name. Where the contract names itself, that name is what the
    page, the caption and now the export all print; where it does not, the
    placeholder stays because it is still better than an empty word.
    """

    symbol_text = str(symbol or "")
    name_text = str(name or "")
    if name_text and (not symbol_text or symbol_text.startswith("TKN-")):
        return name_text
    return symbol_text or name_text


def asset_display_name(symbol: str | None, events: Iterable[DecodedTransferEvent]) -> str | None:
    """The name a case prints for a symbol, resolved once for every call site.

    A contract that answers no symbol is given a placeholder (TKN-000000) so a
    decoder never prints an empty word. The links, the caption and the page
    resolve such a contract to what it calls itself; the transaction subtitles,
    the conservation block and the trail were still printing the placeholder, so
    the export disagreed with the screen about the same transfer. The placeholder
    stays only where nothing resolves it.
    """

    key = str(symbol or "")
    if not key.startswith("TKN-"):
        return symbol
    for event in events:
        if str(event.token_symbol or "") == key and getattr(event, "token_name", None):
            return display_name(key, str(event.token_name))
    return symbol


#: Standards whose "amount" is a count of tokens rather than money. One spam
#: NFT reported as 311,286,495 units would otherwise be the largest asset in any
#: case it landed in.
NON_FUNGIBLE_STANDARDS = frozenset({"ERC721", "TRC721", "ERC1155"})


def dominant_token(events: Iterable[DecodedTransferEvent], *, root: str | None = None) -> str | None:
    """The asset a case is about, for one-asset reporting.

    Counted by transfers rather than by value on purpose. A single airdropped
    spam token can carry a larger nominal amount than every real transfer in a
    case, so value-based dominance would pick the spam and quietly drop the
    asset the case is about. The Phemex window is the worked example: it carries
    a spam token called NFT at 311,286,495 units beside the 6,913,472 TRX that
    was stolen, and ranking by amount puts the spam first.

    The cost of counting is the opposite case, and it is a known weakness rather
    than a solved one: a busy hot wallet that makes many small coin payments and
    one large token transfer is counted as a coin case. On the Kyrrex theft a
    window starting at the theft block reads 4 USDT transfers against 9 TRX ones
    and reports the case in TRX. `root` is accepted so a caller can measure from
    the traced wallet later; today it changes nothing.
    """

    counts: dict[str, int] = defaultdict(int)
    totals: dict[str, float] = defaultdict(float)
    for event in events:
        counts[event.token_symbol] += 1
        totals[event.token_symbol] += event.amount
    if not counts:
        return None
    return max(counts, key=lambda symbol: (counts[symbol], totals[symbol]))


def wallet_flows(events: Iterable[DecodedTransferEvent], *, token_symbol: str | None = None) -> dict[str, WalletFlow]:
    """Inflow and outflow per wallet, for one token."""

    flows: dict[str, WalletFlow] = {}
    for event in events:
        if token_symbol is not None and event.token_symbol != token_symbol:
            continue
        sender = flows.setdefault(event.from_address, WalletFlow(event.from_address, event.token_symbol))
        recipient = flows.setdefault(event.to_address, WalletFlow(event.to_address, event.token_symbol))
        sender.outflow += event.amount
        sender.out_count += 1
        recipient.inflow += event.amount
        recipient.in_count += 1
    return flows


def wallets_needing_opening_balance(
    flows: dict[str, WalletFlow], *, tolerance: float = DEFAULT_TOLERANCE
) -> list[str]:
    """Wallets whose visible outflow runs past their visible inflow.

    These are the wallets where a transfer-only view says "money appeared", and
    the only honest way to settle it is to read the balance they started with.
    """

    candidates = [
        flow
        for flow in flows.values()
        if flow.outflow > flow.inflow * (1.0 + tolerance) and flow.outflow > 0
    ]
    candidates.sort(key=lambda flow: flow.outflow - flow.inflow, reverse=True)
    return [flow.address for flow in candidates]


def build_conservation(
    events: Iterable[DecodedTransferEvent],
    *,
    balances: dict[str, Any] | None = None,
    window_start_block: int = 0,
    window_end_block: int = 0,
    window_ends_at_head: bool = True,
    balance_lookup_limit: int = 0,
    incomplete_wallets: set[str] | None = None,
    tolerance: float = DEFAULT_TOLERANCE,
    token_symbol: str | None = None,
) -> ConservationReport:
    """Per-wallet conservation, with opening balances where they were read.

    ``balances`` maps a lowercased address to a balance point from the chain
    client (``balance``, ``method``, ``complete``, ``note``). Wallets without an
    entry keep ``balance_method="not_available"`` and are excluded from the
    conserving count rather than assumed to conserve.
    """

    events = list(events)
    # The asset the case follows, when the caller has already decided it: the
    # trail and the conservation check must name the same unit, and the trail
    # picks by the value that left the traced wallet rather than by transfer
    # count. Without one, the count rule is the fallback.
    symbol = token_symbol or dominant_token(events)
    flows = wallet_flows(events, token_symbol=symbol)
    incomplete = {address.lower() for address in (incomplete_wallets or set())}
    lookup = {address.lower(): point for address, point in (balances or {}).items()}

    wallets: list[WalletConservation] = []
    conserving = 0
    unexplained: list[str] = []
    needing = wallets_needing_opening_balance(flows, tolerance=tolerance)

    for address, flow in sorted(flows.items(), key=lambda item: item[1].inflow + item[1].outflow, reverse=True):
        point = lookup.get(address.lower())
        opening = float(point.balance) if point is not None else None
        method = str(getattr(point, "method", "not_available")) if point is not None else "not_available"
        complete = bool(getattr(point, "complete", False)) if point is not None else False
        note = getattr(point, "note", None) if point is not None else None
        if address.lower() in incomplete:
            complete = False
            note = (note + " " if note else "") + "Transfer list for this wallet was truncated, so the totals are partial."

        closing = None
        retained = None
        if opening is not None and window_ends_at_head:
            closing = opening + flow.inflow - flow.outflow
            retained = closing - opening

        if opening is not None:
            base = opening + flow.inflow
            ratio = (flow.outflow / base) if base > 0 else None
        else:
            ratio = (flow.outflow / flow.inflow) if flow.inflow > 0 else None

        if opening is not None and ratio is not None and ratio <= 1.0 + tolerance:
            conserving += 1
        elif opening is not None and ratio is not None and ratio > 1.0 + tolerance:
            unexplained.append(address)

        wallets.append(
            WalletConservation(
                address=address,
                token_symbol=asset_display_name(flow.token_symbol, events) or flow.token_symbol,
                inflow=round(flow.inflow, 6),
                outflow=round(flow.outflow, 6),
                opening_balance=None if opening is None else round(opening, 6),
                closing_balance=None if closing is None else round(closing, 6),
                retained=None if retained is None else round(retained, 6),
                outflow_ratio=None if ratio is None else round(ratio, 6),
                balance_method=method if method in {"live", "derived_from_live"} else "not_available",
                complete=complete,
                note=note,
            )
        )

    return ConservationReport(
        token_symbol=asset_display_name(symbol, events) or symbol,
        window_start_block=window_start_block,
        window_end_block=window_end_block,
        window_ends_at_head=window_ends_at_head,
        wallets=wallets,
        conserving_wallets=conserving,
        wallets_needing_opening_balance=len(needing),
        unexplained_wallets=unexplained,
        balance_lookups=len(lookup),
        balance_lookup_limit=balance_lookup_limit,
    )
