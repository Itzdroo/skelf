"""How much of a case the fetch actually reached.

Every provenance claim depends on this. If half a case's value enters from
wallets whose own inflow was never fetched, then no statement below that depth
can be made, and a report that omits the number is overstating what it knows.

Two things are reported:

* the wallets that were seen but never queried, and how much of the root's
  inflow comes from them;
* every address whose transfer list was cut short, with what the cut left out.

The transfer lists are cut by value, not by time, so a big exit is never the
row that gets dropped. What remains is a partial total, and it is reported as
partial rather than passed off as complete.
"""

from __future__ import annotations

from typing import Any, Iterable

from app.models.schemas import DecodedTransferEvent, TraceCoverage, TransferCoverage

_REASONS = {"value_cap", "page_budget"}


def build_coverage(
    result: Any,
    events: Iterable[DecodedTransferEvent],
    *,
    root: str,
) -> TraceCoverage:
    """Coverage for one trace, from the ingestion result and its decoded events."""

    events = list(events)
    queried = {str(address).lower() for address in getattr(result, "queried_addresses", set())}
    discovered = {str(address).lower() for address in getattr(result, "discovered_addresses", set())}
    root_key = root.lower()

    root_inflow = 0.0
    unproven_inflow = 0.0
    for event in events:
        if event.to_address.lower() != root_key:
            continue
        root_inflow += event.amount
        if event.from_address.lower() not in queried:
            unproven_inflow += event.amount

    truncated: list[TransferCoverage] = []
    for item in getattr(result, "truncations", []) or []:
        reason = str(getattr(item, "reason", "value_cap"))
        truncated.append(
            TransferCoverage(
                address=str(getattr(item, "address", "")),
                reason=reason if reason in _REASONS else "value_cap",
                total_rows=int(getattr(item, "total_rows", 0) or 0),
                kept_rows=int(getattr(item, "kept_rows", 0) or 0),
                dropped_rows=int(getattr(item, "dropped_rows", 0) or 0),
                dropped_value=getattr(item, "dropped_value", None),
                largest_dropped_value=getattr(item, "largest_dropped_value", None),
                token_symbol=getattr(item, "token_symbol", None),
            )
        )

    not_queried = max(0, len(discovered - queried))
    return TraceCoverage(
        requested_depth=int(getattr(result, "requested_depth", 0) or 0),
        depth_reached=int(getattr(result, "depth_reached", 0) or 0),
        wallets_discovered=len(discovered),
        wallets_queried=len(queried),
        wallets_not_queried=not_queried,
        inflow_from_unqueried_wallets=round(unproven_inflow, 6),
        inflow_from_unqueried_share=round(min(1.0, unproven_inflow / root_inflow), 6) if root_inflow else 0.0,
        truncated=truncated,
        stopped_early=bool(getattr(result, "stopped_reason", "")),
        stopped_reason=(getattr(result, "stopped_reason", "") or None),
        stopped_note=(getattr(result, "stopped_note", "") or None),
        **_window_cut(result),
    )


def _window_cut(result: Any) -> dict[str, Any]:
    """Blocks requested, blocks read for tokens, and why the rest were not.

    The two reasons are different admissions and are never merged: "cap" is our
    own range cap stopping the read, "provider" is a read that was refused or
    failed. A total built on part of a window is a floor either way, and the
    sentence says which.
    """

    requested = int(getattr(result, "blocks_requested", 0) or 0)
    read = int(getattr(result, "blocks_read_for_tokens", 0) or 0)
    reason = str(getattr(result, "blocks_not_read_reason", "none") or "none")
    if reason not in {"cap", "provider", "budget", "none"}:
        reason = "cap"
    if requested <= 0 or read >= requested:
        return {
            "blocks_requested": max(requested, read),
            "blocks_read_for_tokens": read,
            "blocks_not_read": 0,
            "blocks_not_read_reason": "none",
            "window_cut_note": None,
        }
    missing = requested - read
    if reason == "cap":
        # The number, not "a fixed number": a reader told only that something was
        # capped cannot tell whether they lost ten blocks or three hundred.
        cap = getattr(result, "block_range_cap", None)
        cap_text = f"{int(cap):,} blocks" if cap else "a fixed number of blocks"
        note = (
            f"Tokens were read for {read} of the {requested} blocks requested; the other {missing} were not "
            f"read because this deployment caps a trace at {cap_text}, so any token total here is a floor "
            "rather than a whole."
        )
    elif reason == "budget":
        # A third admission, and it is ours: the window was larger than one
        # trace's log, address or time budget, so the part that fit was read and
        # the rest was not. It is not a cap on the deployment and not a provider
        # refusing - the reader can act on it by asking for a narrower window.
        note = (
            f"Tokens were read for {read} of the {requested} blocks requested; the other {missing} were not "
            "read because the window is larger than one trace's budget, so the first part of it was read and "
            "any token total here is a floor rather than a whole."
        )
    else:
        note = (
            f"Tokens were read for {read} of the {requested} blocks requested; the other {missing} were not "
            "read because a provider refused or failed the read, so any token total here is a floor rather than "
            "a whole."
        )
    return {
        "blocks_requested": requested,
        "blocks_read_for_tokens": read,
        "blocks_not_read": missing,
        "blocks_not_read_reason": reason,
        "window_cut_note": note,
    }
