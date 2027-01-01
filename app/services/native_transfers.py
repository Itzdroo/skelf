"""Native value movements: the money a token-transfer read cannot see.

A trace is built from ERC-20 and ERC-721 ``Transfer`` logs. That is what a token
drain leaves behind, and it is what every published figure was read from. A drain
that moves the chain's own coin leaves no such log: the value sits in the
transaction's own ``value`` field, or in an internal call a contract makes while
it unwinds a position, or in a self-destruct paying out. The Euler exploiter's
window is the case that proved it - 110 blocks, thirteen transactions against the
root, no transfer log at all, and 88,752 ETH leaving it - and the trace came back
with zero nodes.

This module reads those movements for one address over one block window, from the
same providers the wallet history is read from and in the same order: the public
explorer, then Alchemy, then Etherscan. Each provider is asked for the address's
normal transactions and its internal ones, which are the two ways the chain's own
coin moves.

Rows are cached per address and window, the way wallet history is cached per
address, so a second trace of the same case does not spend the calls again. What
comes back is the app's event model with ``asset_standard="NATIVE"``, so nothing
downstream has to guess whether a row is a token transfer or the chain's own
coin, and nothing is folded into the token rows.
"""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from app.core.chains import get_chain_config
from app.models.schemas import DecodedTransferEvent
from app.services.tron_client import stable_log_index
from app.services.wallet_history import (
    ALCHEMY_SOURCE,
    BLOCKSCOUT_SOURCE,
    ETHERSCAN_SOURCE,
    HISTORY_COMPLETE,
    HISTORY_DISABLED,
    HISTORY_PAGE_CAP,
    HISTORY_RATE_LIMITED,
    HISTORY_READ_ERROR,
)

# The placeholder the rest of the EVM tooling uses for "the chain's own coin".
# A native row is not a token contract, and putting the wrapped-token address or
# the zero address here would let a later reader count it as one, so it carries
# the conventional pseudo-address and the asset standard says what it is.
NATIVE_ASSET_CONTRACT = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
NATIVE_STANDARD = "NATIVE"
NATIVE_EVENT_TYPE = "native_transfer"
NATIVE_DECIMALS = 18

# The public explorer answers the Etherscan-compatible account API, which takes a
# block range and pages by offset - the two things a windowed read needs. The v2
# API the history path uses has no block-range filter on an address's internal
# transactions, so it cannot answer this question.
BLOCKSCOUT_NATIVE_BASES: dict[str, str] = {
    "ethereum": "https://eth.blockscout.com/api",
}
ETHERSCAN_NATIVE_BASE = "https://api.etherscan.io/v2/api"
ETHERSCAN_PAGE_SIZE = 100
ALCHEMY_PAGE_SIZE = 1000
ALCHEMY_MAX_PAGE_SIZE = 1000
DEFAULT_NATIVE_PAGES = 3
MAX_NATIVE_PAGES = 10
DEFAULT_NATIVE_TTL_SECONDS = 24 * 3600
ETHERSCAN_RETRY_SECONDS = 0.45
FETCH_TIMEOUT_SECONDS = 20.0


@dataclass(frozen=True)
class NativeFetch:
    """Rows for one address, the provider that answered, and how the read ended.

    ``fallback_from`` names the provider asked first and refused, the way the
    history fetch does: a window read through the backup is a different claim
    from one read straight through, and the case says so rather than passing it
    off as normal.
    """

    rows: list[dict]
    source: str = ""
    status: str = HISTORY_COMPLETE
    fallback_from: str = ""


def native_symbol(chain: str) -> str:
    """What the chain calls its own coin, so a row prints ETH and not a guess."""

    try:
        return get_chain_config(chain).native_symbol
    except Exception:  # an unknown chain still gets a label rather than a crash
        return "NATIVE"


def native_decimals(chain: str) -> int:
    """How many decimals the chain's own coin has.

    ETH has 18 and TRX has 6. Dividing a TRX amount by 10**18 reports a
    millionth of the money that moved, and the trail, the conservation check and
    the value cards all read this number, so it is asked per chain rather than
    assumed.
    """

    try:
        return int(get_chain_config(chain).native_decimals)
    except Exception:  # an unknown chain still gets a sane default
        return NATIVE_DECIMALS


def native_row_to_event(row: dict, *, chain: str, depth: int = 0) -> DecodedTransferEvent | None:
    """One provider row in the app's event model, or None when it moved nothing."""

    value = int(row.get("value_wei") or 0)
    sender = str(row.get("from") or "")
    recipient = str(row.get("to") or "")
    if value <= 0 or not sender or not recipient:
        return None
    decimals = native_decimals(chain)
    return DecodedTransferEvent(
        contract_address=NATIVE_ASSET_CONTRACT,
        event_type=NATIVE_EVENT_TYPE,
        asset_standard=NATIVE_STANDARD,
        from_address=sender,
        to_address=recipient,
        value_raw=value,
        amount=value / float(10**decimals),
        token_symbol=native_symbol(chain),
        decimals=decimals,
        token_id=None,
        block_number=int(row.get("block_number") or 0),
        block_timestamp=int(row.get("block_timestamp") or 0),
        tx_hash=str(row.get("tx_hash") or ""),
        log_index=int(row.get("index") or 0),
        depth=max(0, int(depth)),
    )


def _row_index(item: dict, *, kind: str, sender: str, recipient: str, value: int, tx_hash: str) -> int:
    """A repeatable index for one movement inside its transaction.

    Two internal calls in one transaction are two movements, and the same
    movement comes back from both participants' queries, so the index has to be
    stable across reads. Etherscan and Blockscout give it as ``traceId``
    (``0_1``) or ``index``; Alchemy gives it inside ``uniqueId`` and otherwise
    leaves it to be derived, exactly as the TRON client derives it.
    """

    if kind == "normal":
        return 0
    # An internal movement is indexed from the movement itself, never from the
    # provider's traceId or index. Those are present in some responses and absent
    # in others, so the same transfer could be named tx:<hash>:2 in one run and
    # tx:<hash>:1162078942 in the next, and a case drawn from the same rows came
    # out with 95 nodes locally and 96 on the deployment. The transaction node is
    # the thing a reader clicks; its identity may not depend on which provider
    # answered.
    return stable_log_index(tx_hash, sender, recipient, value)


def explorer_row(item: dict, *, kind: str) -> dict | None:
    """An Etherscan-shaped row (Etherscan v2 and Blockscout's account API agree).

    A failed transaction moved nothing, so it is dropped rather than reported as
    a transfer of zero; a contract creation is reported against the created
    address, which is where the value went.
    """

    if str(item.get("isError") or "0") == "1":
        return None
    if str(item.get("txreceipt_status") or "1") == "0":
        return None
    sender = str(item.get("from") or "")
    recipient = str(item.get("to") or item.get("contractAddress") or "")
    if not sender or not recipient:
        return None
    try:
        value = int(str(item.get("value") or 0))
    except ValueError:
        return None
    if value <= 0:
        return None
    tx_hash = str(item.get("hash") or item.get("transactionHash") or "")
    try:
        timestamp = int(str(item.get("timeStamp") or 0))
    except ValueError:
        timestamp = 0
    try:
        block_number = int(str(item.get("blockNumber") or 0))
    except ValueError:
        block_number = 0
    return {
        "block_number": block_number,
        "block_timestamp": timestamp,
        "tx_hash": tx_hash,
        "from": sender,
        "to": recipient,
        "value_wei": value,
        "kind": kind,
        "index": _row_index(item, kind=kind, sender=sender, recipient=recipient, value=value, tx_hash=tx_hash),
    }


def alchemy_row(item: dict) -> dict | None:
    """An ``alchemy_getAssetTransfers`` row for the native categories."""

    sender = item.get("from")
    recipient = item.get("to")
    if not (sender and recipient):
        return None
    raw = (item.get("rawContract") or {}).get("value")
    value = 0
    if raw not in (None, "", "0x"):
        try:
            value = int(str(raw), 16)
        except ValueError:
            value = 0
    if value <= 0:
        # ``value`` is the human amount; a provider that omits the raw hex still
        # tells us what moved, and 18 decimals is this chain's own unit.
        try:
            value = int(round(float(item.get("value") or 0) * 10**NATIVE_DECIMALS))
        except (TypeError, ValueError):
            value = 0
    if value <= 0:
        return None
    try:
        block_number = int(str(item.get("blockNum") or "0x0"), 16)
    except ValueError:
        block_number = 0
    metadata = item.get("metadata") or {}
    stamp = str(metadata.get("blockTimestamp") or "")
    timestamp = 0
    if stamp:
        try:
            from datetime import datetime

            timestamp = int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp())
        except ValueError:
            timestamp = 0
    tx_hash = str(item.get("hash") or "")
    kind = "internal" if str(item.get("category") or "") == "internal" else "normal"
    return {
        "block_number": block_number,
        "block_timestamp": timestamp,
        "tx_hash": tx_hash,
        "from": str(sender),
        "to": str(recipient),
        "value_wei": value,
        "kind": kind,
        "index": _row_index(item, kind=kind, sender=str(sender), recipient=str(recipient), value=value, tx_hash=tx_hash),
    }


def _get_json(url: str, *, timeout: float) -> dict:
    request = urllib.request.Request(
        url, headers={"accept": "application/json", "user-agent": "skelf-native-transfers/1"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _explorer_status(payload: dict) -> tuple[list[dict], str]:
    """Rows and how the page ended, from the Etherscan-compatible envelope."""

    status = str(payload.get("status", ""))
    message = str(payload.get("message", ""))
    result = payload.get("result")
    if status == "1" and isinstance(result, list):
        return result, HISTORY_COMPLETE
    combined = f"{message} {result}".lower()
    if status == "0" and ("no transactions found" in combined or "no records found" in combined):
        # An address that moved nothing in this window is a finished read, not a
        # failed one: the two used to be the same value and they are not the
        # same fact.
        return [], HISTORY_COMPLETE
    if "rate limit" in combined or "too many" in combined:
        return [], HISTORY_RATE_LIMITED
    return [], HISTORY_READ_ERROR


def _explorer_page(url: str, *, timeout: float, retry_delay: float) -> tuple[list[dict], str]:
    """One page, asked again once when the provider says it is going too fast.

    Etherscan's free tier allows three calls a second and a walk asks for two per
    address, so a throttle is the ordinary case rather than an incident. One
    retry after a short wait turns most of them into a read; a second throttle is
    returned as a refusal, and a refusal is reported as unavailable rather than as
    an empty window. A page that is not finished is never passed off as the
    window, so a partial list cannot be read as the whole of it.
    """

    for attempt in (0, 1):
        try:
            payload = _get_json(url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            status = HISTORY_RATE_LIMITED if exc.code == 429 else HISTORY_READ_ERROR
            if status == HISTORY_RATE_LIMITED and not attempt:
                time.sleep(retry_delay)
                continue
            return [], status
        except (urllib.error.URLError, OSError, ValueError):
            return [], HISTORY_READ_ERROR
        items, page_status = _explorer_status(payload)
        if page_status == HISTORY_RATE_LIMITED and not attempt:
            time.sleep(retry_delay)
            continue
        return items, page_status
    return [], HISTORY_RATE_LIMITED


def fetch_explorer_native(
    address: str,
    from_block: int,
    to_block: int,
    *,
    pages: int,
    base_url: str,
    api_key: str | None = None,
    chain_id: int | None = None,
    timeout: float = FETCH_TIMEOUT_SECONDS,
    source: str = ETHERSCAN_SOURCE,
    retry_delay: float = ETHERSCAN_RETRY_SECONDS,
) -> NativeFetch:
    """Native movements for one address over one window, from an explorer API.

    Two actions are asked for - ``txlist`` for the transactions the address sent
    or received, ``txlistinternal`` for the value its contracts passed around
    inside them - because a drain usually shows up in the second and not the
    first. A page that cannot be read ends the read rather than returning the
    rows collected so far, so a partial list is never passed off as the window.
    """

    depth = max(1, min(int(pages), MAX_NATIVE_PAGES))
    rows: list[dict] = []
    truncated = False
    for action, kind in (("txlist", "normal"), ("txlistinternal", "internal")):
        for page in range(1, depth + 1):
            params: dict[str, str] = {
                "module": "account",
                "action": action,
                "address": address,
                "startblock": str(int(from_block)),
                "endblock": str(int(to_block)),
                "page": str(page),
                "offset": str(ETHERSCAN_PAGE_SIZE),
                "sort": "asc",
            }
            if chain_id is not None:
                params["chainid"] = str(chain_id)
            if api_key:
                params["apikey"] = api_key
            items, page_status = _explorer_page(
                f"{base_url}?{urllib.parse.urlencode(params)}",
                timeout=timeout,
                retry_delay=retry_delay,
            )
            if page_status != HISTORY_COMPLETE:
                return NativeFetch(rows=[], source=source, status=page_status)
            rows.extend(row for row in (explorer_row(item, kind=kind) for item in items) if row is not None)
            if len(items) < ETHERSCAN_PAGE_SIZE:
                break
        else:
            truncated = True
    return NativeFetch(rows=rows, source=source, status=HISTORY_PAGE_CAP if truncated else HISTORY_COMPLETE)


def fetch_blockscout_native(
    address: str,
    from_block: int,
    to_block: int,
    *,
    pages: int = DEFAULT_NATIVE_PAGES,
    base_url: str = BLOCKSCOUT_NATIVE_BASES["ethereum"],
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> NativeFetch:
    return fetch_explorer_native(
        address,
        from_block,
        to_block,
        pages=pages,
        base_url=base_url,
        timeout=timeout,
        source=BLOCKSCOUT_SOURCE,
    )


def fetch_etherscan_native(
    address: str,
    from_block: int,
    to_block: int,
    *,
    pages: int = DEFAULT_NATIVE_PAGES,
    api_key: str | None = None,
    base_url: str = ETHERSCAN_NATIVE_BASE,
    chain_id: int = 1,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> NativeFetch:
    if not api_key:
        return NativeFetch(rows=[], source=ETHERSCAN_SOURCE, status=HISTORY_DISABLED)
    return fetch_explorer_native(
        address,
        from_block,
        to_block,
        pages=pages,
        base_url=base_url,
        api_key=api_key,
        chain_id=chain_id,
        timeout=timeout,
        source=ETHERSCAN_SOURCE,
    )


def _alchemy_page(
    direction: dict,
    page_key: str | None,
    *,
    rpc_url: str,
    from_block: int,
    to_block: int,
    timeout: float,
    page_size: int,
) -> tuple[list[dict], str | None, str]:
    call: dict = {
        "fromBlock": hex(int(from_block)),
        "toBlock": hex(int(to_block)),
        "category": ["external", "internal"],
        "maxCount": hex(page_size),
        "withMetadata": True,
        "excludeZeroValue": True,
        "order": "asc",
        **direction,
    }
    if page_key:
        call["pageKey"] = page_key
    payload = {"jsonrpc": "2.0", "id": 1, "method": "alchemy_getAssetTransfers", "params": [call]}
    request = urllib.request.Request(
        rpc_url,
        data=json.dumps(payload).encode(),
        headers={
            "content-type": "application/json",
            "accept": "application/json",
            "user-agent": "skelf-native-transfers/1",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        return [], None, HISTORY_RATE_LIMITED if exc.code == 429 else HISTORY_READ_ERROR
    except (urllib.error.URLError, OSError, ValueError):
        return [], None, HISTORY_READ_ERROR
    error = body.get("error") or {}
    if error:
        code = int(error.get("code") or 0)
        return [], None, HISTORY_RATE_LIMITED if code in (-32005, 429) else HISTORY_READ_ERROR
    result = body.get("result") or {}
    return result.get("transfers") or [], result.get("pageKey") or None, HISTORY_COMPLETE


def fetch_alchemy_native(
    address: str,
    from_block: int,
    to_block: int,
    *,
    pages: int = DEFAULT_NATIVE_PAGES,
    rpc_url: str | None = None,
    timeout: float = FETCH_TIMEOUT_SECONDS,
    page_size: int = ALCHEMY_PAGE_SIZE,
) -> NativeFetch:
    """Native movements through Alchemy, which filters by one side at a time."""

    if not rpc_url:
        return NativeFetch(rows=[], source=ALCHEMY_SOURCE, status=HISTORY_DISABLED)
    size = max(1, min(int(page_size), ALCHEMY_MAX_PAGE_SIZE))
    depth = max(1, min(int(pages), MAX_NATIVE_PAGES))
    rows: list[dict] = []
    status = HISTORY_COMPLETE
    for direction in ({"fromAddress": address}, {"toAddress": address}):
        page_key: str | None = None
        for _ in range(depth):
            transfers, page_key, page_status = _alchemy_page(
                direction,
                page_key,
                rpc_url=rpc_url,
                from_block=from_block,
                to_block=to_block,
                timeout=timeout,
                page_size=size,
            )
            if page_status != HISTORY_COMPLETE:
                return NativeFetch(rows=[], source=ALCHEMY_SOURCE, status=page_status)
            rows.extend(row for row in (alchemy_row(item) for item in transfers) if row is not None)
            if not page_key:
                break
        else:
            if page_key:
                status = HISTORY_PAGE_CAP
    return NativeFetch(rows=rows, source=ALCHEMY_SOURCE, status=status)


class NativeTransferCache:
    """One row per (address, window, provider): the fetched rows, with a TTL."""

    CREATE = """
        create table if not exists native_transfers (
            address text not null,
            chain text not null,
            provider text not null default '',
            from_block integer not null,
            to_block integer not null,
            rows_json text not null,
            fetched_at integer not null,
            source text not null default '',
            status text not null default '',
            primary key (address, chain, provider, from_block, to_block)
        )
        """

    def __init__(self, db_path: Path, *, ttl_seconds: int = DEFAULT_NATIVE_TTL_SECONDS) -> None:
        self.db_path = Path(db_path)
        self.ttl_seconds = ttl_seconds
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(self.CREATE)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.execute("pragma journal_mode=wal")
        return connection

    def get(
        self, address: str, chain: str, from_block: int, to_block: int, provider: str
    ) -> tuple[list[dict], str, str] | None:
        with self._connect() as connection:
            row = connection.execute(
                "select rows_json, fetched_at, source, status from native_transfers "
                "where address = ? and chain = ? and provider = ? and from_block = ? and to_block = ?",
                (address.lower(), chain, provider, int(from_block), int(to_block)),
            ).fetchone()
        if row is None:
            return None
        rows_json, fetched_at, source, status = row
        if self.ttl_seconds and int(time.time()) - int(fetched_at) > self.ttl_seconds:
            return None
        return json.loads(rows_json), source or "", status or HISTORY_COMPLETE

    def put(
        self,
        address: str,
        chain: str,
        from_block: int,
        to_block: int,
        rows: list[dict],
        *,
        provider: str,
        source: str,
        status: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "insert or replace into native_transfers "
                "(address, chain, provider, from_block, to_block, rows_json, fetched_at, source, status) "
                "values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    address.lower(),
                    chain,
                    provider,
                    int(from_block),
                    int(to_block),
                    json.dumps(rows),
                    int(time.time()),
                    source,
                    status,
                ),
            )


class NativeTransferProvider:
    """Cache in front of the read: the public explorer, then Alchemy, then Etherscan.

    The order is the history path's order, for the same reason: the public
    explorer needs no key, Alchemy is the endpoint the deployment already traces
    through, and Etherscan is the keyed stand-in that answers when both refuse.
    A provider that answers with a partial list is not a read: the caller gets the
    rows it did return and the status says the list was cut, so a window is never
    silently reported as complete when it was not.
    """

    def __init__(
        self,
        cache: NativeTransferCache,
        *,
        pages: int = DEFAULT_NATIVE_PAGES,
        blockscout_bases: dict[str, str] | None = None,
        alchemy_rpc_url: str | None = None,
        etherscan_api_key: str | None = None,
        etherscan_base_url: str = ETHERSCAN_NATIVE_BASE,
        timeout: float = FETCH_TIMEOUT_SECONDS,
        blockscout_fetcher=fetch_blockscout_native,
        alchemy_fetcher=fetch_alchemy_native,
        etherscan_fetcher=fetch_etherscan_native,
    ) -> None:
        if pages < 1 or pages > MAX_NATIVE_PAGES:
            raise ValueError(f"native transfer pages must be between 1 and {MAX_NATIVE_PAGES}, got {pages}")
        self.cache = cache
        self.pages = pages
        self.blockscout_bases = dict(blockscout_bases if blockscout_bases is not None else BLOCKSCOUT_NATIVE_BASES)
        self.alchemy_rpc_url = alchemy_rpc_url
        self.etherscan_api_key = etherscan_api_key
        self.etherscan_base_url = etherscan_base_url
        self.timeout = timeout
        self.blockscout_fetcher = blockscout_fetcher
        self.alchemy_fetcher = alchemy_fetcher
        self.etherscan_fetcher = etherscan_fetcher

    def supports(self, chain: str) -> bool:
        key = chain.lower()
        return key in self.blockscout_bases or self.alchemy_ready(key) or self.etherscan_ready(key)

    def alchemy_ready(self, chain: str) -> bool:
        return chain.lower() == "ethereum" and "alchemy" in (self.alchemy_rpc_url or "").lower()

    def etherscan_ready(self, chain: str) -> bool:
        return bool(self.etherscan_api_key) and get_chain_config(chain).chain_id is not None

    def _fetch(self, address: str, chain: str, from_block: int, to_block: int) -> NativeFetch:
        primary_status = HISTORY_COMPLETE
        base = self.blockscout_bases.get(chain.lower())
        if base:
            primary = self.blockscout_fetcher(
                address, from_block, to_block, pages=self.pages, base_url=base, timeout=self.timeout
            )
            if primary.status in (HISTORY_COMPLETE, HISTORY_PAGE_CAP):
                return primary
            primary_status = primary.status
        if self.alchemy_ready(chain):
            fallback = self.alchemy_fetcher(
                address,
                from_block,
                to_block,
                pages=self.pages,
                rpc_url=self.alchemy_rpc_url,
                timeout=self.timeout,
            )
            if fallback.status in (HISTORY_COMPLETE, HISTORY_PAGE_CAP):
                return NativeFetch(
                    rows=fallback.rows,
                    source=ALCHEMY_SOURCE,
                    status=fallback.status,
                    fallback_from=BLOCKSCOUT_SOURCE if base else "",
                )
            primary_status = fallback.status
        if self.etherscan_ready(chain):
            second = self.etherscan_fetcher(
                address,
                from_block,
                to_block,
                pages=self.pages,
                api_key=self.etherscan_api_key,
                base_url=self.etherscan_base_url,
                chain_id=int(get_chain_config(chain).chain_id or 1),
                timeout=self.timeout,
            )
            if second.status in (HISTORY_COMPLETE, HISTORY_PAGE_CAP):
                return NativeFetch(
                    rows=second.rows,
                    source=ETHERSCAN_SOURCE,
                    status=second.status,
                    fallback_from=BLOCKSCOUT_SOURCE if base else "",
                )
            primary_status = second.status
        # Every configured source refused. The refusal is kept, because an empty
        # window and a window nobody could read are different facts.
        return NativeFetch(rows=[], source=BLOCKSCOUT_SOURCE if base else "", status=primary_status)

    def _cached_fetch(self, address: str, chain: str, from_block: int, to_block: int) -> NativeFetch:
        requested = BLOCKSCOUT_SOURCE if chain.lower() in self.blockscout_bases else "native"
        cached = self.cache.get(address, chain, from_block, to_block, requested)
        if cached is not None:
            rows, source, status = cached
            return NativeFetch(rows=rows, source=source, status=status)
        fetched = self._fetch(address, chain, from_block, to_block)
        # Written under the key the lookup reads. The composite key this used to
        # write ("blockscout:eth+fallback:etherscan:eth") was never asked for
        # again, so every ask for an address went back to the providers: two
        # calls each time, which on Etherscan's free tier (three calls a second)
        # turned the second ask into a rate limit and the rate limit into "no
        # transfer out of it carries on the value". The provider that answered is
        # kept in the row, so a read through the backup is still named as one.
        # Only a read that finished is cached: a refusal is asked again.
        if fetched.status in (HISTORY_COMPLETE, HISTORY_PAGE_CAP):
            self.cache.put(
                address,
                chain,
                from_block,
                to_block,
                fetched.rows,
                provider=requested,
                source=fetched.source,
                status=fetched.status,
            )
        return fetched

    def events_for(
        self, address: str, chain: str, from_block: int, to_block: int, *, depth: int = 0
    ) -> tuple[list[DecodedTransferEvent], NativeFetch]:
        """The address's native movements in the window, and how the read ended."""

        fetched = self._cached_fetch(address, chain, from_block, to_block)
        events = [
            event
            for event in (native_row_to_event(row, chain=chain, depth=depth) for row in fetched.rows)
            if event is not None
        ]
        return events, fetched


class ChainNativeProvider:
    """One native provider per chain, behind the interface the walk calls.

    The walk asks two questions of a native provider - does this chain have one,
    and give me this address's movements in this window - and it should not have
    to know that Ethereum answers through an explorer's account API and TRON
    through its own client. A chain with no provider answers "no" rather than
    raising, because a chain that cannot read its own coin is a gap to report and
    not a trace to fail.
    """

    def __init__(self, providers: dict[str, Any]) -> None:
        self._providers = {str(chain).lower(): provider for chain, provider in providers.items()}

    def supports(self, chain: str) -> bool:
        provider = self._providers.get(str(chain).lower())
        if provider is None:
            return False
        supports = getattr(provider, "supports", None)
        return bool(supports(chain)) if callable(supports) else True

    def events_for(
        self, address: str, chain: str, from_block: int, to_block: int, *, depth: int = 0
    ) -> tuple[list[DecodedTransferEvent], NativeFetch]:
        provider = self._providers.get(str(chain).lower())
        if provider is None:
            return [], NativeFetch(rows=[], source="", status=HISTORY_READ_ERROR)
        return provider.events_for(address, chain, from_block, to_block, depth=depth)
