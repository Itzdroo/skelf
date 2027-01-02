"""The paragraph a complainant reads first.

Every other section of the report is written for someone who knows what a hop is.
This one is for the person whose money it was: what happened, where it went, how
far, and where it stopped. It is built from the trace and nothing else, so it can
only say what the trace found.

There is deliberately no fixed closing line. A template that ends every case the
same way asserts, in the cases where it does not hold, something the trace never
found - which is the class of bug this whole report is written to avoid. Each
case gets its own sentence from the five situations below, and a case that fits
none of them says less rather than something confident.
"""

from __future__ import annotations

from typing import Any

# Where the money ended up, as the trace saw it.
STOPPED_AT_EXCHANGE = "exchange"
STOPPED_AT_CONTRACT = "contract"
STOPPED_AT_WALLET = "wallet"
NOT_FOLLOWED = "not_followed"
# Value came in and nothing went out: the Euler exploiter's own wallet, and the
# common shape of a holding address. It used to fall into NOT_FOLLOWED, which
# said money left the wallet and every transfer out landed on infrastructure -
# two claims the trace never made, on the case where it made neither.
RECEIVED_AND_HELD = "received_and_held"


def _name(entity: Any) -> str:
    if entity is None:
        return ""
    label = getattr(entity, "label", "") or ""
    name = getattr(entity, "name", "") or ""
    return label or name


def _is_non_fungible(hop: Any) -> bool:
    """Whether this hop moved a token that is one thing rather than a sum.

    An ERC-721 "amount" is a count of tokens, not money, and the page says so
    beside the exit hop. The paragraph written for the person whose money it was
    used to print it as an amount anyway - "Money left the wallet - 1.00 BSIDE" -
    which is a number a complainant would carry into a filing.
    """

    standard = str(getattr(hop, "asset_standard", "") or "").upper()
    return standard in {"ERC721", "TRC721"}


def _amount(hop: Any) -> str:
    amount = float(getattr(hop, "amount", 0.0) or 0.0)
    symbol = str(getattr(hop, "token_symbol", "") or "the token")
    if _is_non_fungible(hop):
        count = int(amount) if amount == int(amount) else amount
        unit = "NFT" if count == 1 else "NFTs"
        return f"{count} {symbol} {unit} (a non-fungible token, not a sum of money)"
    if amount >= 1000:
        return f"{amount:,.0f} {symbol}"
    if amount >= 1:
        return f"{amount:,.2f} {symbol}"
    return f"{amount:.6f} {symbol}"


def where_it_stopped(
    *, exit_hop: Any, trail: Any, has_events: bool, protocol_addresses: frozenset[str] = frozenset()
) -> str:
    """Which of the four situations this case is, from what the trace found."""

    if exit_hop is None:
        if has_events and _nothing_left(trail):
            return RECEIVED_AND_HELD
        return NOT_FOLLOWED
    if getattr(exit_hop, "entity", None) is not None:
        return STOPPED_AT_EXCHANGE
    if not has_events:
        return NOT_FOLLOWED
    if str(getattr(exit_hop, "address", "")).lower() in {a.lower() for a in protocol_addresses}:
        # It left into a contract the case itself called: a step, not a destination.
        return STOPPED_AT_CONTRACT
    hops = list(getattr(trail, "hops", []) or [])
    if not hops:
        # Value left the traced wallet and the trace has no onward step for it.
        return NOT_FOLLOWED
    # A last hop whose recipient never moved anything on is where it stopped.
    return STOPPED_AT_WALLET


def _nothing_left(trail: Any) -> bool:
    """Whether the traced wallet paid nothing out in the window.

    ``root_outflow`` is what the trail attributed out of the root after the dust
    cut, so zero means no reportable value left it. A trail that does not carry
    the number (an older caller) answers False and keeps the previous wording.
    """

    outflow = getattr(trail, "root_outflow", None)
    if outflow is None:
        return False
    hops = list(getattr(trail, "hops", []) or [])
    return float(outflow) == 0.0 and not hops


def _reached_wallets(hops: list[Any]) -> int:
    """How many wallets the trail's value reached, not how many wallets sent it.

    Counting distinct senders made a one-hop fan-out read as a single wallet: every
    transfer in it comes from the traced wallet, so the paragraph said the money
    "was passed through 1 wallet" while the report listed ten recipients. A root
    paying ten wallets is a different finding from a clean chain through one
    intermediary, and it is the one an investigator acts on.
    """

    recipients = {str(getattr(hop, "to_address", "") or "").lower() for hop in hops}
    recipients.discard("")
    return len(recipients)


def build_plain_summary(
    *,
    exit_hop: Any,
    trail: Any,
    has_events: bool,
    protocol_addresses: frozenset[str] = frozenset(),
    token_symbol: str | None = None,
    exit_hop_held: bool = False,
) -> str | None:
    """One short paragraph, or None when there is not enough to say anything true."""

    situation = where_it_stopped(
        exit_hop=exit_hop,
        trail=trail,
        has_events=has_events,
        protocol_addresses=protocol_addresses,
    )
    hops = list(getattr(trail, "hops", []) or [])
    reached = _reached_wallets(hops)

    if situation == NOT_FOLLOWED:
        if not has_events:
            return (
                "In the blocks this report covers, no transfer left the wallet. That can mean the money moved "
                "before or after this window, or that it left in a way this trace does not read. It does not mean "
                "nothing happened."
            )
        if exit_hop is None:
            return (
                "Money left the wallet, and every transfer out landed somewhere this report treats as "
                "infrastructure - an exchange, a contract or a known service - so it could not follow the value "
                "onward. That is where this trace stops, and it is not a statement that the trail ends there."
            )
        if _is_non_fungible(exit_hop):
            return (
                f"A non-fungible token left the wallet - {_amount(exit_hop)} - and this trace could not follow it "
                "past the address it reached. It is one asset rather than an amount, so there is no sum to report. "
                "The report says what was found, and does not claim to know where it is now."
            )
        if exit_hop_held:
            # The trace followed the value to a wallet that then moved nothing on.
            # That is a followed trail that ends at a holding address, not a trace
            # that lost the money: the Swerve case printed "could not follow it
            # past the address it reached" over a graph whose last node held all of
            # it, which reads as a failure where the finding is the destination.
            return (
                f"Money left the wallet - {_amount(exit_hop)} - and reached a wallet that has not moved it on "
                "inside the blocks this report covers. The trace stops there because nothing further left that "
                "address, which makes it the place to look rather than a dead end."
            )
        return (
            f"Money left the wallet - {_amount(exit_hop)} - and this trace could not follow it past the address it "
            "reached. The report says what was found, and does not claim to know where the money is now."
        )

    if situation == RECEIVED_AND_HELD:
        return (
            "In the blocks this report covers, no value left the traced wallet: value moved into it, and the "
            "report follows what arrived and where it came from. This trace cannot say what happened to that "
            "value after this window, and that is not a statement that the money is still in the wallet."
        )

    if situation == STOPPED_AT_EXCHANGE:
        name = _name(getattr(exit_hop, "entity", None))
        who = name or "an exchange"
        return (
            f"Money left the wallet and reached {who}, an address an exchange controls. What happens to it after "
            "that is inside the exchange's own records, and only the exchange can say what it did with it. This is "
            "the point at which a request to the exchange is the next step."
        )

    if situation == STOPPED_AT_CONTRACT:
        return (
            f"Money left the wallet into a contract this case called, rather than into another person's wallet, so "
            f"the trace follows it through that contract's own transfers. It reaches {reached} "
            f"{'wallet' if reached == 1 else 'wallets'} on the way. A contract is not a place money sits: it is a step, "
            "and the trace says what came out of it."
        )

    # STOPPED_AT_WALLET
    if _is_non_fungible(exit_hop):
        return (
            f"A non-fungible token left the wallet - {_amount(exit_hop)} - and reached {reached} "
            f"{'wallet' if reached == 1 else 'wallets'} before this trace lost sight of it. It is one asset rather "
            "than an amount, so there is no sum to report; the report lists what "
            f"{'that wallet' if reached == 1 else 'each of those wallets'} did with it."
        )
    # The hop's own asset, not the case's dominant one: the sentence is about what
    # left the wallet, and the hop card beside it now names that asset. Taking the
    # dominant token made one document name two different assets for one event.
    token = str(getattr(exit_hop, "token_symbol", "") or "") or token_symbol or "the value"
    return (
        f"Money left the wallet as {token} and reached {reached} "
        f"{'wallet' if reached == 1 else 'wallets'} before this trace lost sight of it. The report lists what "
        f"{'that wallet' if reached == 1 else 'each of those wallets'} did with it, which is what an investigator "
        "reads first."
    )
