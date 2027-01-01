"""What counts as a movement, decided once, before anything reads the list.

Every total in the product - the trail, the conservation check, the value cards,
the ranking, the report's sentences - is arithmetic over the decoded transfer
list. Each of those readers used to defend itself, or not, and the ones that did
not defend themselves inherited whatever the chain and the provider handed over:
an amount of 2**256-1 that prints as 1.15e+71, a transfer of zero that is not a
transfer, a token whose decimals nobody knew.

This module is the one place that decides. A row either is a movement or it is
not, and a row that is not is counted by reason and named in the payload, so a
reader can see what was left out instead of trusting that nothing was.

Three rules it does not enforce, on purpose:

* dust. Whether an amount is noise depends on the rest of the case, so it is
  decided in the trail where the case's own numbers are known. Dust rows stay in
  the list and are reported, never deleted.
* pricing. There is no price source in this repository, so nothing here turns an
  amount into a value.
* identity. A row keeps the identity the decoder gave it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models.schemas import DecodedTransferEvent

#: Half of the uint256 range. TronGrid returns 2**256-1 on some transfers
#: touching attacker addresses, and no real supply of any token comes close.
IMPOSSIBLE_AMOUNT = 2**255

#: Why a row was not admitted. These strings travel into the payload.
IMPOSSIBLE = "impossible_amount"
ZERO = "zero_amount"
NO_ADDRESS = "missing_address"

#: How many excluded rows are listed individually. The counts carry the rest.
MAX_LISTED_EXCLUSIONS = 50


@dataclass
class Admission:
    """The rows that are movements, and the ones that are not, by reason."""

    events: list[DecodedTransferEvent] = field(default_factory=list)
    excluded: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    # One entry per row that was not admitted: which row and why. A reader who
    # asks "why is this not in the total" gets an answer from the payload.
    rows: list[dict] = field(default_factory=list)

    @property
    def dropped(self) -> int:
        return sum(self.excluded.values())

    def summary(self) -> str | None:
        """One sentence naming what was left out, or None when nothing was."""

        if not self.excluded:
            return None
        parts = []
        if self.excluded.get(IMPOSSIBLE):
            parts.append(
                f"{self.excluded[IMPOSSIBLE]} transfer(s) carrying an impossible amount "
                f"(2**255 or above), which is a sentinel rather than money"
            )
        if self.excluded.get(ZERO):
            parts.append(f"{self.excluded[ZERO]} transfer(s) of zero, which moved nothing")
        if self.excluded.get(NO_ADDRESS):
            parts.append(f"{self.excluded[NO_ADDRESS]} transfer(s) with no sender or recipient")
        if not parts:
            return None
        return (
            "Left out of every total below, and named here rather than dropped quietly: "
            + "; ".join(parts)
            + "."
        )


def admit(events: list[DecodedTransferEvent]) -> Admission:
    """Split decoded rows into movements and non-movements."""

    admitted: list[DecodedTransferEvent] = []
    excluded: dict[str, int] = {}
    rows: list[dict] = []
    for event in events:
        reason = _rejection(event)
        if reason is None:
            admitted.append(event)
        else:
            excluded[reason] = excluded.get(reason, 0) + 1
            if len(rows) < MAX_LISTED_EXCLUSIONS:
                rows.append(
                    {
                        "tx_hash": str(event.tx_hash or ""),
                        "log_index": int(event.log_index or 0),
                        "reason": reason,
                        "token_symbol": str(event.token_symbol or ""),
                        "amount": float(event.amount or 0.0),
                    }
                )
    result = Admission(events=admitted, excluded=excluded, rows=rows)
    sentence = result.summary()
    if sentence:
        result.notes.append(sentence)
    return result


def _rejection(event: DecodedTransferEvent) -> str | None:
    if not str(event.from_address or "") or not str(event.to_address or ""):
        return NO_ADDRESS
    try:
        raw = int(event.value_raw or 0)
    except (TypeError, ValueError):
        return IMPOSSIBLE
    if raw >= IMPOSSIBLE_AMOUNT:
        return IMPOSSIBLE
    # An ERC-721's value is a count of one token, and an ERC-1155's is a count of
    # editions; both are real movements at amount 1 and neither is money. A zero
    # of anything moved nothing.
    if raw <= 0 and float(event.amount or 0.0) <= 0.0:
        return ZERO
    return None
