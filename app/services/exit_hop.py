"""The structural exit hop: where the money first left the victim wallet.

This is deliberately not learned. It is the first outgoing transfer from the
traced address that does not land on a known exchange, a protocol contract, a
token contract or a burn address. An investigator reads it first, then works
down the model's ranking of the wallets downstream of it.
"""

from __future__ import annotations

from app.models.schemas import DecodedTransferEvent, ExitHop


BURN_ADDRESSES = frozenset(
    {
        "0x0000000000000000000000000000000000000000",
        "0x000000000000000000000000000000000000dead",
    }
)

# Dollars-pegged assets, which are the one class whose units can be read as value
# without a price source. Used only to choose which asset to headline, never to
# state what the case was worth.
STABLE_SYMBOLS = frozenset(
    {"USDC", "USDT", "DAI", "TUSD", "BUSD", "FDUSD", "USDD", "PYUSD", "USDP", "GUSD", "USDE"}
)

# One whole coin of the chain's own asset. Below this the native row reads as a
# gas-level movement, and headlining it over a large token transfer would be the
# same defect as headlining dust.
NATIVE_FLOOR = 1.0


def _significance(event: DecodedTransferEvent) -> tuple[int, float]:
    """Which of several assets leaving together deserves the headline.

    Chain order decides the identity of the hop - the block and the wallet - and
    it stays the tie-break so the same input gives the same answer. It is the
    wrong rule for choosing the asset to put in front of a reader: on the Relay
    case the first row by log index was 0.00501 AAVE while 53.4457 ETH and
    84,075.20 USDC left the same wallet in the same block.

    The order is value-bearing first, by class, because there is no price source
    and the tool will not invent one:

    1. the chain's own coin, when at least one whole coin moved;
    2. a dollar-pegged stablecoin;
    3. anything else, largest amount first.

    Within a class the larger amount wins, which is a fair comparison there and
    only there.
    """

    standard = str(event.asset_standard or "").upper()
    if standard == "NATIVE" and float(event.amount) >= NATIVE_FLOOR:
        return (0, -float(event.amount))
    if str(event.token_symbol or "").upper() in STABLE_SYMBOLS:
        return (1, -float(event.amount))
    return (2, -float(event.amount))


def resolve_exit_hop(
    events: list[DecodedTransferEvent],
    *,
    target: str,
    exchange_addresses: frozenset[str] = frozenset(),
    protocol_addresses: frozenset[str] = frozenset(),
    burn_addresses: frozenset[str] = frozenset(),
    max_skipped: int = 10,
) -> ExitHop | None:
    """Return the first non-infrastructure hop out of ``target``, or None."""

    if not events:
        return None

    target_key = target.lower()
    token_contracts = {event.contract_address.lower() for event in events}
    excluded = (
        set(exchange_addresses)
        | set(protocol_addresses)
        | token_contracts
        | BURN_ADDRESSES
        | {address.lower() for address in burn_addresses}
    )

    skipped: list[str] = []
    # The order is the chain's order, and it is total. Two transfers in one block
    # carry their own log indexes, which are unique inside a transaction but not
    # across transactions - and a native row's index is synthesised, so it can
    # collide with a token row's. Ordering on (block, log index) alone left the
    # first hop to whichever read answered first: on the WazirX case the exit hop
    # was a GNO transfer in one run and 15,298 ETH in another, same address, and a
    # report that names a different asset each time cannot be defended. The
    # transaction hash is the tie-break that makes the same input give the same
    # answer, and the asset standard after it for rows inside one transaction.
    outgoing = sorted(
        (event for event in events if event.from_address.lower() == target_key),
        key=lambda event: (
            event.block_number,
            event.tx_hash.lower(),
            event.log_index,
            str(event.asset_standard or ""),
            event.to_address.lower(),
        ),
    )
    for event in outgoing:
        recipient = event.to_address.lower()
        if recipient in excluded:
            if len(skipped) < max_skipped:
                skipped.append(recipient)
            continue
        # The hop is the first block in which value left for a wallet that is not
        # infrastructure. Which asset that block is remembered by is a separate
        # decision, taken below on what carries value rather than on what sorted
        # first, so a dust transfer cannot become the headline.
        together = [
            candidate
            for candidate in outgoing
            if candidate.block_number == event.block_number
            and candidate.to_address.lower() == recipient
        ]
        headline = min(
            together,
            key=lambda candidate: (
                _significance(candidate),
                candidate.tx_hash.lower(),
                candidate.log_index,
                str(candidate.asset_standard or ""),
            ),
        )
        return ExitHop(
            address=headline.to_address,
            tx_hash=headline.tx_hash,
            block_number=headline.block_number,
            amount=headline.amount,
            token_symbol=headline.token_symbol,
            asset_standard=headline.asset_standard,
            skipped_addresses=skipped,
            assets_in_hop=len({str(candidate.token_symbol or "") for candidate in together}),
        )
    return None
