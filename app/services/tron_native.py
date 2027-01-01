"""The chain's own coin on TRON, as a first-class asset.

On Ethereum the native read follows ETH through an explorer's account API. On
TRON there was no native read at all: the trace client read TRC-20 transfers
and nothing else, so a case showed the token legs and missed the coin. Every
documented exchange theft with a TRON leg moved native TRX, which means the
published attacker wallet sat on the one leg the tool could not see, and a trace
from the victim reached a different address entirely.

This module puts TRX in the same place ETH already sits. The rows come back from
``TronClient.native_transfer_rows`` in the shape the Ethereum native read
produces, ``native_row_to_event`` turns them into events marked ``NATIVE`` rather
than as token transfers, and the walk, the trail rules, the conservation check
and the value cards read them with no special case. The only thing that differs
is the number of decimals, which comes from the chain config: six for TRX, not
eighteen.
"""

from __future__ import annotations

from typing import Any, Callable

from app.services.native_transfers import NativeFetch, native_row_to_event
from app.services.wallet_history import HISTORY_COMPLETE, HISTORY_PAGE_CAP, HISTORY_READ_ERROR


class TronNativeProvider:
    """Native TRX for one address, in the interface the native walk calls."""

    def __init__(self, client_factory: Callable[[], Any]) -> None:
        self._client_factory = client_factory

    def supports(self, chain: str) -> bool:
        return str(chain).lower() == "tron"

    def events_for(
        self,
        address: str,
        chain: str,
        from_block: int,
        to_block: int,
        depth: int = 0,
    ) -> tuple[list[Any], NativeFetch]:
        client = self._client_factory()
        before = len(getattr(client, "warnings", []) or [])
        try:
            rows = client.native_transfer_rows(address, int(from_block), int(to_block))
        except Exception as exc:  # a refused read is a status, not a crashed trace
            return [], NativeFetch(rows=[], source="trongrid", status=HISTORY_READ_ERROR, fallback_from=str(exc)[:120])
        # The client records a warning when it stopped paging with more on the
        # server, so the caller can tell a complete list from a cut one.
        truncated = len(getattr(client, "warnings", []) or []) > before
        events = [
            event
            for event in (native_row_to_event(row, chain=chain, depth=depth) for row in rows)
            if event is not None
        ]
        return events, NativeFetch(
            rows=rows,
            source="trongrid",
            status=HISTORY_PAGE_CAP if truncated else HISTORY_COMPLETE,
        )
