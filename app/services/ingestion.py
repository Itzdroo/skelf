from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from app.core.chains import get_chain_config
from app.core.exceptions import AnalyzerError
from app.models.schemas import AnalyzeRequest, DecodedTransferEvent
from app.services.native_transfers import native_symbol
from app.services.wallet_history import (
    HISTORY_COMPLETE,
    HISTORY_PAGE_CAP,
    HISTORY_RATE_LIMITED,
    HISTORY_READ_ERROR,
)
from app.services.web3_client import EthereumClient

# How many participant reads one level may run at once. The client's own limiters
# still bound the call and credit rate, so this only removes the latency each
# call would otherwise spend waiting on the previous one; it cannot push a trace
# past the ceiling the client enforces.
MAX_PARALLEL_FETCHES = 8


@dataclass
class IngestionResult:
    raw_logs: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    # Coverage bookkeeping: who we asked the chain about, who we merely saw.
    queried_addresses: set[str] = field(default_factory=set)
    discovered_addresses: set[str] = field(default_factory=set)
    depth_reached: int = 0
    requested_depth: int = 0
    from_block: int = 0
    to_block: int = 0
    to_block_is_head: bool = False
    truncations: list[Any] = field(default_factory=list)
    # Blocks the caller asked for, blocks read for tokens, and why the rest were
    # not read: "cap" when our own range cap cut the window, "provider" when a
    # read was refused or failed, "none" when nothing was left unread. A reader
    # deciding whether to trust a total needs to know which of the two happened.
    blocks_requested: int = 0
    blocks_read_for_tokens: int = 0
    blocks_not_read_reason: str = "none"
    # The cap this deployment applies, so the coverage sentence can name the
    # number instead of saying "a fixed number of blocks".
    block_range_cap: int | None = None
    # A window that moved the chain's own coin and no tokens. These are read by a
    # second pass, over the window the caller asked for, and they are kept apart
    # from raw_logs so nothing downstream can mistake one for a Transfer log.
    native_events: list[DecodedTransferEvent] = field(default_factory=list)
    # Native movements the value-following pass added while crossing a contract.
    # Kept apart from native_events until the native read has run, so the two
    # cannot overwrite each other.
    followed_native_events: list[DecodedTransferEvent] = field(default_factory=list)
    native_window: tuple[int, int] | None = None
    native_source: str = ""
    native_status: str = ""
    # Addresses whose native list was cut at the per-address row cap. Their
    # totals in the case are partial, and the report says so on the row.
    native_cut_addresses: set[str] = field(default_factory=set)
    # Set when the walk stopped itself rather than finishing: the budget it ran
    # out of ("time" or "addresses") and a sentence saying what it covered. A
    # partial trace that says so is worth more than a request that dies.
    stopped_reason: str = ""
    stopped_note: str = ""
    # How many batches a batched walk read in this run, and the block its cursor
    # stands at. Zero on a single-pass walk.
    batches_read: int = 0


class IngestionEngine:
    def __init__(self, native_provider: Any = None) -> None:
        # The native read is wired in once, rather than passed on every call, so
        # the walk's own signature stays the two arguments it has always taken
        # and a test that stubs fetch keeps working.
        self.native_provider = native_provider

    def fetch(
        self,
        request: AnalyzeRequest,
        client: EthereumClient,
        *,
        clock: Any = None,
        native_provider: Any = None,
        job: Any = None,
        job_store: Any = None,
        batch_blocks: int = 0,
    ) -> IngestionResult:
        requested_to_block = request.to_block
        from_block, to_block = client.resolve_block_range(request.from_block, requested_to_block)
        # What the caller asked for, before the log-read cap below. A native read
        # is a different question to a different API, so it is not held to the
        # cap that exists to keep eth_getLogs inside a free tier's quota.
        requested_from, requested_to = from_block, to_block
        range_warnings: list[str] = []
        cap = client.max_block_range
        requested = to_block - from_block + 1
        blocks_requested = requested
        blocks_cut_by_cap = 0
        to_block_is_head = requested_to_block == "latest"
        if requested > cap:
            # Wide ranges make free-tier RPC providers reject the log fetch.
            # Clamp to a safe window and tell the user instead of failing.
            range_warnings.append(
                f"Block range capped to {cap} blocks per analysis on this deployment "
                f"(requested {requested}). Adjust From/To block to scan a different window."
            )
            blocks_cut_by_cap = requested - cap
            to_block = from_block + cap - 1
            # A clamped window stops short of the head block, which matters for
            # conservation: a balance read now would include later transfers.
            to_block_is_head = False
        if request.target_type == "transaction":
            logs = client.get_transfer_logs_for_transaction(request.target)
            for log in logs:
                log["analysisDepth"] = 0
            target_key = _address_key(client, request.target)
            return IngestionResult(
                raw_logs=logs,
                warnings=_client_warnings(client),
                queried_addresses={target_key},
                discovered_addresses={target_key},
                from_block=from_block,
                to_block=to_block,
                to_block_is_head=to_block_is_head,
                truncations=_client_truncations(client),
            )
        if job is not None and job_store is not None and batch_blocks > 0:
            result = self._trace_batched(
                client=client,
                chain=request.chain,
                root_address=request.target,
                from_block=from_block,
                to_block=to_block,
                max_depth=min(request.max_depth, 4),
                max_logs=request.max_total_logs or client.settings.max_total_logs,
                clock=clock,
                job=job,
                job_store=job_store,
                batch_blocks=int(batch_blocks),
            )
        else:
            result = self._trace_address(
                client=client,
                chain=request.chain,
                root_address=request.target,
                from_block=from_block,
                to_block=to_block,
                max_depth=min(request.max_depth, 4),
                max_logs=request.max_total_logs or client.settings.max_total_logs,
                clock=clock,
            )
        result.warnings = range_warnings + result.warnings
        result.blocks_requested = blocks_requested
        result.blocks_read_for_tokens = max(0, to_block - from_block + 1)
        result.blocks_not_read_reason = "cap" if blocks_cut_by_cap > 0 else "none"
        result.block_range_cap = cap
        result.from_block = from_block
        result.to_block = to_block
        result.requested_depth = min(request.max_depth, 4)
        result.to_block_is_head = to_block_is_head
        result.truncations = _client_truncations(client)
        native = native_provider if native_provider is not None else self.native_provider
        if native is not None:
            self._read_native(
                result,
                request=request,
                client=client,
                native_provider=native,
                requested_from=requested_from,
                requested_to=requested_to,
                token_window=(from_block, to_block),
                token_warnings=list(range_warnings),
                clock=clock,
            )
        if result.followed_native_events:
            # These came from crossing a contract, not from the native walk, so
            # they are added after it and named: a reader has to know which
            # movements were followed by amount match through a swap.
            result.native_events = list(result.native_events) + list(result.followed_native_events)
            # The "native read found no movements" sentence was written before
            # these existed, and on a case that converted through a contract it
            # then sat two lines above a warning saying native movements were
            # found. A document that says both is a document a reader stops
            # trusting, so the earlier sentence is corrected rather than left to
            # argue with the later one.
            result.warnings = [
                _native_none_corrected(warning, len(result.followed_native_events))
                if NATIVE_NONE_PREFIX in warning
                else warning
                for warning in result.warnings
            ]
            result.warnings.append(
                f"{len(result.followed_native_events)} native movement(s) came from following the value through a "
                "contract that converted the asset; they are the other side of that swap, not a wallet-to-wallet "
                "transfer."
            )
        result.warnings = result.warnings + _client_warnings(client)
        if clock is not None and getattr(clock, "stopped_reason", ""):
            # A walk that stopped itself keeps everything it read and says where
            # it stopped: a partial trace that admits it is worth more than a
            # request that dies and shows the reader nothing.
            result.stopped_reason = str(clock.stopped_reason)
            result.stopped_note = str(getattr(clock, "stopped_note", ""))
            result.warnings.append(result.stopped_note)
        return result

    def _read_native(
        self,
        result: IngestionResult,
        *,
        request: AnalyzeRequest,
        client: EthereumClient,
        native_provider: Any,
        requested_from: int,
        requested_to: int,
        token_window: tuple[int, int],
        token_warnings: list[str],
        clock: Any = None,
    ) -> None:
        """Follow the chain's own coin in the window.

        A window that moved no token is either quiet or moved its money as ETH,
        and the second is the case that used to come back empty - the Euler
        exploiter's window moved 88,752 ETH through thirteen transactions and not
        one transfer log. There the walk is the whole read.

        A window that moved both is the Bybit shape: 401,346 ETH left alongside
        90,375 stETH, the token read found the stETH, and the ETH leg - 78% of the
        value - was invisible because this pass refused to run. So it runs there
        too, but only for the traced wallet: one address, no expansion. That is a
        deliberate partial read rather than a quiet one, and the note says which.
        """

        # Which chains have a native read is the provider's question, not this
        # function's: TRON answers it with TronNativeProvider, and the guard that
        # used to say "EVM only" is what left every TRX leg invisible.
        supports = getattr(native_provider, "supports", None)
        if callable(supports) and not supports(request.chain):
            return
        # A window that moved tokens as well is read for the traced wallet only.
        # The token read already paid for the rest of the walk, so this pass is one
        # address and no expansion; it is on by default because the coin leg is
        # real value and leaving it out was a silent hole (Swerve: 37.748 ETH).
        root_only = bool(result.raw_logs)
        if root_only and not bool(getattr(getattr(client, "settings", None), "native_read_root_when_tokens", False)):
            return
        settings = getattr(client, "settings", None)
        if not bool(getattr(settings, "native_transfers_enabled", True)):
            return
        max_blocks = int(getattr(settings, "native_max_blocks", 2000) or 2000)
        native_to = min(int(requested_to), int(requested_from) + max_blocks - 1)
        events, warnings, source, status, depth, queried, discovered, cut = self._trace_native(
            client=client,
            provider=native_provider,
            chain=request.chain,
            root_address=request.target,
            from_block=int(requested_from),
            to_block=native_to,
            max_depth=0
            if root_only
            else min(request.max_depth, int(getattr(settings, "native_max_depth", 1))),
            max_events=request.max_total_logs or client.settings.max_total_logs,
            max_addresses=1
            if root_only
            else int(getattr(settings, "native_max_addresses", 25) or 25),
            rows_per_address=int(getattr(settings, "native_max_rows_per_address", 100) or 100),
            clock=clock,
        )
        if native_to < int(requested_to):
            warnings.append(
                f"The native read covers blocks {requested_from}-{native_to}, its {max_blocks}-block cap; "
                "the rest of the requested window was not read."
            )
        result.native_source = source
        result.native_status = status
        result.native_cut_addresses = {address.lower() for address in cut}
        # The native walk asked these addresses itself, so coverage has to count
        # them: without this the root's own inflow reads as coming from a wallet
        # nobody fetched, which is the opposite of what happened.
        result.queried_addresses |= queried
        result.discovered_addresses |= discovered
        if events and root_only:
            # The token read is the case here; this pass adds the traced wallet's
            # own coin to it and says what it did not cover.
            result.native_events = events
            result.native_window = (int(requested_from), native_to)
            result.native_source = source
            result.native_status = status
            result.warnings.extend(warnings)
            result.warnings.append(
                f"Blocks {token_window[0]}-{token_window[1]} moved tokens as well, so the chain's own coin was "
                f"read for the traced wallet only: {len(events)} native "
                f"{'transfer' if len(events) == 1 else 'transfers'}. {native_symbol(request.chain)} legs of the "
                "other wallets on this graph are not covered, so a value total here is a floor rather than a whole."
            )
            return
        if events:
            result.native_events = events
            result.native_window = (int(requested_from), native_to)
            result.from_block = int(requested_from)
            result.to_block = native_to
            result.to_block_is_head = result.to_block_is_head and native_to == int(requested_to)
            result.depth_reached = max(result.depth_reached, depth)
            # The cap line described the log read, and the case did not stop at
            # it: leaving it in would tell the reader the window ended where the
            # tokens did, while the trail behind it runs past that block.
            result.warnings = [warning for warning in result.warnings if warning not in token_warnings]
            result.warnings.extend(warnings)
            result.warnings.append(
                f"No token transfers in blocks {token_window[0]}-{token_window[1]}, so this trace follows the "
                f"chain's own coin over blocks {requested_from}-{native_to}: normal and internal transactions, "
                "marked native rather than as token transfers."
            )
            return
        result.warnings.extend(warnings)
        result.warnings.append(
            native_warning(
                status=status,
                raw_logs=result.raw_logs,
                requested_from=requested_from,
                native_to=native_to,
            )
        )

    def _trace_native(
        self,
        *,
        client: EthereumClient,
        provider: Any,
        chain: str,
        root_address: str,
        from_block: int,
        to_block: int,
        max_depth: int,
        max_events: int,
        max_addresses: int,
        rows_per_address: int = 100,
        clock: Any = None,
    ) -> tuple[list[DecodedTransferEvent], list[str], str, str, int, set[str], set[str], set[str]]:
        """Breadth-first over native value, with the token walk's budget rules.

        The same three rules apply, because they are about a trace and not about
        an asset: one address budget, counterparties kept by the value they
        carried when the budget cannot cover them all, and a cap on rows that
        drops the smallest rather than the newest.
        """

        root = client.normalize_address(root_address)
        budget = max(1, min(int(max_addresses), int(client.max_trace_addresses)))
        seen_addresses: set[str] = set()
        queued: set[str] = {_address_key(client, root)}
        discovered: set[str] = {_address_key(client, root)}
        seen_events: dict[tuple[str, int], DecodedTransferEvent] = {}
        warnings: list[str] = []
        truncated: list[str] = []
        cut_rows: list[tuple[str, int, int]] = []
        source = ""
        status = ""
        depth_reached = 0
        frontier: list[tuple[str, int]] = [(root, 0)]

        while frontier:
            next_level: dict[str, tuple[str, int, float]] = {}
            to_read: list[tuple[str, int]] = []
            for address, depth in frontier:
                key = _address_key(client, address)
                if key in seen_addresses:
                    continue
                if len(seen_addresses) >= budget:
                    warnings.append(
                        f"native address cap of {budget} reached at depth {depth}; the wallets below this line were not read"
                    )
                    break
                seen_addresses.add(key)
                depth_reached = max(depth_reached, depth)
                to_read.append((address, depth))

            fetched: list[list[DecodedTransferEvent]] = []
            for address, depth in to_read:
                if _spent(clock):
                    _stop(
                        clock,
                        f"the trace stopped at its {int(getattr(clock, 'seconds', 0))}-second budget while reading "
                        f"native transfers, after reading {len(seen_addresses)} address(es) at depth {depth_reached}; "
                        "everything above this line was read",
                    )
                    break
                events, fetch = provider.events_for(address, chain, from_block, to_block, depth=depth)
                source = source or fetch.source
                status = status or fetch.status
                if fetch.status == HISTORY_PAGE_CAP:
                    truncated.append(address)
                if depth and len(events) > rows_per_address:
                    # One hop out, an address is often a pool or a router whose
                    # own native activity is the whole chain's business. The cut
                    # keeps what connects to this case first and fills with the
                    # largest after that, so the case's own edges survive it.
                    known = seen_addresses | queued
                    connecting = [
                        event
                        for event in events
                        if _other_side(event, address) in known
                    ]
                    if len(connecting) > rows_per_address:
                        connecting = sorted(connecting, key=lambda event: event.amount, reverse=True)[
                            :rows_per_address
                        ]
                    rest = sorted(
                        (event for event in events if event not in connecting),
                        key=lambda event: event.amount,
                        reverse=True,
                    )
                    kept = connecting + rest[: max(0, rows_per_address - len(connecting))]
                    cut_rows.append((address, len(events), len(kept)))
                    events = sorted(kept, key=lambda event: (event.block_number, event.log_index))
                fetched.append(events)
            _record_work(clock, logs=len(seen_events), addresses=len(seen_addresses))
            for (address, depth), address_events in zip(to_read, fetched):
                for event in address_events:
                    key = (event.tx_hash, event.log_index)
                    existing = seen_events.get(key)
                    if existing is None or depth < existing.depth:
                        seen_events[key] = event.model_copy(update={"depth": depth})
                    for neighbor in (event.from_address, event.to_address):
                        neighbor_key = _address_key(client, neighbor)
                        discovered.add(neighbor_key)
                        if depth >= max_depth:
                            continue
                        if neighbor_key in seen_addresses or neighbor_key in queued:
                            continue
                        current = next_level.get(neighbor_key)
                        if current is None:
                            next_level[neighbor_key] = (neighbor, depth + 1, event.amount)
                        else:
                            next_level[neighbor_key] = (current[0], current[1], current[2] + event.amount)

            remaining = budget - len(seen_addresses)
            if remaining <= 0:
                if next_level:
                    warnings.append(
                        f"{len(next_level)} counterparties at depth {depth_reached + 1} were not read: the native address cap is {budget}"
                    )
                break
            ordered = sorted(next_level.values(), key=lambda item: item[2], reverse=True)
            if len(ordered) > remaining:
                warnings.append(
                    f"kept the {remaining} highest-value of {len(ordered)} counterparties at depth {depth_reached + 1}; "
                    f"the other {len(ordered) - remaining} were not read"
                )
                ordered = ordered[:remaining]
            frontier = [(address, depth) for address, depth, _ in ordered]
            for address, depth, _ in ordered:
                queued.add(_address_key(client, address))

        if truncated:
            warnings.append(
                f"the native transfer list for {len(truncated)} address(es) was cut at the page cap "
                f"({truncated[0]} first); some movements in this window are not shown"
            )
        for address, total, kept in cut_rows:
            warnings.append(
                f"one hop out, {address} moved native value {total} times in this window and {kept} of those rows "
                f"are shown: the list was cut at {rows_per_address} rows, keeping what touches this case first and "
                "then the largest. A pool or router's own withdrawals are its traffic, not this case's."
            )
        events = list(seen_events.values())
        if events:
            # A provider that reports no timestamp would drop the row from any
            # case with a timeline on it, so the block's own time is read once
            # per block from the trace client, which caches it.
            missing = {event.block_number for event in events if not event.block_timestamp}
            stamps = {block: client.get_block_timestamp(block) for block in missing}
            events = [
                event if event.block_timestamp else event.model_copy(update={"block_timestamp": stamps[event.block_number]})
                for event in events
            ]
        events.sort(key=lambda event: (event.block_number, event.log_index))
        if len(events) > max_events:
            kept = sorted(events, key=lambda event: event.amount, reverse=True)[:max_events]
            warnings.append(
                f"native row cap of {max_events} reached: kept the largest {max_events} movements and dropped "
                f"{len(events) - max_events} of {len(events)}"
            )
            kept.sort(key=lambda event: (event.block_number, event.log_index))
            events = kept
        return (
            events,
            warnings,
            source,
            status,
            depth_reached,
            seen_addresses,
            discovered,
            {address for address, _total, _kept in cut_rows},
        )

    def _trace_batched(
        self,
        *,
        client: EthereumClient,
        chain: str,
        root_address: str,
        from_block: int,
        to_block: int,
        max_depth: int,
        max_logs: int,
        clock: Any,
        job: Any,
        job_store: Any,
        batch_blocks: int,
    ) -> IngestionResult:
        """Read the window in batches, continuing from the stored cursor.

        Each batch is a complete walk of its own sub-window, and the cursor is
        written after each one, so a run that spends its budget leaves the next
        run something to continue from rather than a window to start again.

        The merge keys on the transaction hash and the log index. Two transfers
        of the same amount between the same pair are two transfers, and a batch
        boundary that cuts a transaction in half must not turn one into two.
        """

        merged: dict[tuple[str, int], dict[str, Any]] = {}
        warnings: list[str] = []
        queried: set[str] = set()
        discovered: set[str] = set()
        depth_reached = 0
        started_at = max(int(getattr(job, "next_block", from_block)), int(from_block))
        last_read = started_at - 1
        batches = 0
        if started_at > int(from_block):
            warnings.append(
                f"this run continued a batched walk at block {started_at}: blocks {from_block}-{started_at - 1} "
                "were read by an earlier run and are not in this payload"
            )
        start = started_at
        per_block = 0.0
        while start <= int(to_block):
            if _spent(clock):
                break
            # The batch is sized from the time left, not from a fixed count: a
            # 50-block batch that takes 28 seconds against a 20-second slot is a
            # batch that was never going to fit, and the budget was only read
            # before it started. The last batch is smaller, not late.
            blocks_this_batch = int(batch_blocks)
            remaining = None
            if clock is not None and hasattr(clock, "remaining"):
                try:
                    remaining = float(clock.remaining())
                except Exception:  # noqa: BLE001 - a clock without a number is no clock
                    remaining = None
            if remaining is not None and per_block > 0:
                affordable = int(max(0.0, remaining - 1.0) / per_block)
                blocks_this_batch = max(1, min(blocks_this_batch, affordable))
            if remaining is not None and remaining <= 0.5:
                break
            end = min(start + blocks_this_batch - 1, int(to_block))
            batch_started = time.monotonic()
            # Phase one: the root's own transfers for this batch, and nothing
            # below it. Expanding here is what made a bigger window produce a
            # smaller case - an address expanded over this batch's blocks was
            # never asked about the next batch's.
            part = self._trace_address(
                client=client,
                chain=chain,
                root_address=root_address,
                from_block=start,
                to_block=end,
                max_depth=0,
                max_logs=max_logs,
                clock=clock,
            )
            for log in part.raw_logs:
                key = (client.log_tx_hash(log), int(log.get("logIndex", 0)))
                merged.setdefault(key, log)
            for warning in part.warnings:
                if warning not in warnings:
                    warnings.append(warning)
            queried |= part.queried_addresses
            discovered |= part.discovered_addresses
            depth_reached = max(depth_reached, part.depth_reached)
            last_read = end
            batches += 1
            spent = time.monotonic() - batch_started
            if end >= start:
                # A running estimate of what a block costs this case, so the next
                # batch is sized from this case's own speed rather than a guess.
                per_block = spent / max(1, end - start + 1)
            job = job_store.advance(job, end + 1)
            if part.stopped_reason:
                break
            start = end + 1

        # Phase two: expand what phase one found, breadth first, over the whole
        # window. Every address is asked about every block of the window exactly
        # once, and the frontier is carried from one level to the next.
        #
        # This used to expand one hop and stop, and it read only the neighbours of
        # the root's own transfers. That is why a wider window produced a smaller
        # case than a narrow one: the extra blocks found more root transfers, but
        # nothing below them was ever asked, so the graph grew by one level and no
        # further. A longer window is now a superset of a shorter one, because the
        # frontier is a function of the logs read rather than of the batch shape.
        root_key = client.normalize_address(root_address).lower()
        budget = max(1, int(getattr(client, "max_trace_addresses", 1)))
        known = {root_key}
        frontier: list[str] = []
        for log in _ordered_logs(merged.values()):
            for neighbour in extract_transfer_neighbors(log):
                key = client.normalize_address(neighbour).lower()
                if key == root_key or key in known:
                    continue
                known.add(key)
                frontier.append(neighbour)
        # Sorted, so two runs that read the same logs expand the same addresses in
        # the same order. Insertion order was a function of which provider answered
        # which batch, which is how the same case could order itself differently.
        frontier.sort(key=lambda address: address.lower())
        expanded = 0
        cut_addresses: list[str] = []
        depth = 1
        while frontier and depth <= max_depth:
            next_frontier: list[str] = []
            for address in frontier:
                if expanded >= budget:
                    cut_addresses.extend(frontier[frontier.index(address):])
                    break
                if clock is not None and getattr(clock, "expired", False):
                    cut_addresses.extend(frontier[frontier.index(address):])
                    break
                # One participant read per address over the whole window. Asking
                # through _trace_address would also read the address
                # contract-scoped, which for a wallet is a second set of chunked
                # calls that returns nothing: on the WazirX window that doubled
                # phase two's cost.
                part_logs = client.get_transfer_logs_for_participant(address, int(from_block), int(to_block))
                expanded += 1
                queried.add(_address_key(client, address))
                depth_reached = max(depth_reached, depth)
                for log in part_logs:
                    log["analysisDepth"] = depth
                    key = (client.log_tx_hash(log), int(log.get("logIndex", 0)))
                    merged.setdefault(key, log)
                    for neighbour in extract_transfer_neighbors(log):
                        neighbour_key = client.normalize_address(neighbour).lower()
                        discovered.add(_address_key(client, neighbour))
                        if neighbour_key in known:
                            continue
                        known.add(neighbour_key)
                        next_frontier.append(neighbour)
            frontier = sorted(next_frontier, key=lambda address: address.lower())
            depth += 1
        if cut_addresses:
            warnings.append(
                f"{len(cut_addresses)} addresses at depth {min(depth, max_depth)} were not asked about this "
                "window: the address budget or the clock stopped the walk there, so anything they moved here "
                "is not on the graph"
            )
        logs = sorted(merged.values(), key=lambda item: (int(item["blockNumber"]), int(item["logIndex"])))
        if len(logs) > max_logs:
            kept = _largest_by_transfer_value(logs, max_logs)
            warnings.append(
                f"log cap of {max_logs} reached across batches: kept the largest {max_logs} transfers and "
                f"dropped {len(logs) - len(kept)} of {len(logs)}"
            )
            logs = sorted(kept, key=lambda item: (int(item["blockNumber"]), int(item["logIndex"])))
        stopped_reason = str(getattr(clock, "stopped_reason", "") or "")
        stopped_note = str(getattr(clock, "stopped_note", "") or "")
        if stopped_note and stopped_note not in warnings:
            warnings.append(stopped_note)
        return IngestionResult(
            raw_logs=logs,
            warnings=warnings,
            queried_addresses=queried,
            discovered_addresses=discovered,
            depth_reached=depth_reached,
            stopped_reason=stopped_reason,
            stopped_note=stopped_note,
            from_block=int(from_block),
            to_block=max(last_read, int(from_block) - 1),
            blocks_read_for_tokens=max(0, last_read - int(from_block) + 1),
            batches_read=batches,
        )

    def _trace_address(
        self,
        *,
        client: EthereumClient,
        root_address: str,
        from_block: int,
        to_block: int,
        max_depth: int,
        max_logs: int,
        clock: Any = None,
        chain: str = "ethereum",
        frontier_in: list[tuple[str, int]] | None = None,
    ) -> IngestionResult:
        """Breadth-first walk out from the root, one depth level at a time.

        Each level is fetched in full, then the next level is chosen by value:
        when the address budget cannot cover every counterparty, the wallets
        carrying the most value are the ones kept. The previous version walked a
        plain queue and stopped wherever the budget ran out, which dropped the
        branch that mattered whenever it happened to be queued last.
        """

        root = client.normalize_address(root_address)
        budget = max(1, int(client.max_trace_addresses))
        seen_addresses: set[str] = set()
        queued: set[str] = {_address_key(client, root)}
        discovered: set[str] = {_address_key(client, root)}
        seen_logs: dict[tuple[str, int], dict[str, Any]] = {}
        warnings: list[str] = []
        depth_reached = 0
        skipped_contracts: list[tuple[str, int]] = []

        contract_check = getattr(client, "is_contract", None)
        contract_logs = client.get_transfer_logs_for_contract(root, from_block, to_block)
        # A contract root is read two ways, because the two queries answer
        # different questions and a case needs both. Scoped to the contract, the
        # answer is every transfer of the token it issues - right for a token,
        # empty for anything else. Scoped to the participant, the answer is the
        # transfers the contract itself sent or received - empty for a token,
        # and the whole case for a pool, a bridge or a protocol.
        #
        # Only the first was read, so a protocol root came back with nothing:
        # beanstalk and penpie each read 100% of their window and produced zero
        # nodes on 31 December 2026, because the money left through BEAN and PNP
        # transfers the contract took part in and nothing was asked about them.
        if contract_check is not None:
            try:
                if contract_check(root):
                    contract_logs = list(contract_logs) + list(
                        client.get_transfer_logs_for_participant(root, from_block, to_block)
                    )
            except AnalyzerError:
                # A code read that fails leaves the case as it was rather than
                # stopping it; the walk below reports what it could read.
                pass
        for log in contract_logs:
            log["analysisDepth"] = 0
            remember_log(seen_logs, client.log_tx_hash(log), int(log["logIndex"]), log)

        if clock is not None:
            clock.check("before the walk")
        # A second-phase read starts at the addresses the first phase found, not
        # at the root: the whole point is to expand them over the whole window.
        frontier: list[tuple[str, int]] = list(frontier_in) if frontier_in else [(root, 0)]
        while frontier:
            next_level: dict[str, tuple[str, int, float]] = {}
            # Decide who this level reads first, in the same order as before, so
            # the address budget, the depth reached and the warnings do not move.
            to_read: list[tuple[str, int]] = []
            for address, depth in frontier:
                key = _address_key(client, address)
                if key in seen_addresses:
                    continue
                if len(seen_addresses) >= budget:
                    warnings.append(
                        f"trace address cap of {budget} reached at depth {depth}; the wallets below this line were not fetched"
                    )
                    break
                # A contract met deeper in has the same problem as one used as
                # the root: the address-scoped query answers with the contract's
                # own transfers, so reading it would fill the graph with a token's
                # activity and call it a wallet. The client says when it can tell.
                if depth and contract_check is not None and contract_check(address):
                    skipped_contracts.append((address, depth))
                    warnings.append(_contract_skip_note(address, get_chain_config(chain).family))
                    continue
                seen_addresses.add(key)
                depth_reached = max(depth_reached, depth)
                to_read.append((address, depth))

            # The reads themselves run together: on TRON each participant is one
            # credit-metered call, and reading them one after another spent more
            # time waiting on latency than on the rate limit the client enforces.
            workers = min(int(getattr(client, "parallel_fetch_workers", 1)), len(to_read) or 1)
            if workers > 1:
                # Parallel reads still have to respect the clock. pool.map blocks
                # until every address in the level is done, so a level of a
                # thousand wallets ran minutes past its budget with the clock
                # never consulted - the failure this guard exists to stop. The
                # submissions are checked instead, and the rest are cancelled.
                fetched = []
                stopped_here = False
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    pending = []
                    queue = list(to_read)
                    while queue or pending:
                        while queue and len(pending) < workers:
                            if _spent(clock):
                                stopped_here = True
                                queue = []
                                break
                            address, _depth = queue.pop(0)
                            pending.append(
                                pool.submit(
                                    client.get_transfer_logs_for_participant, address, from_block, to_block
                                )
                            )
                        if not pending:
                            break
                        done = pending.pop(0)
                        try:
                            fetched.append(done.result())
                        except Exception:  # noqa: BLE001 - a failed read is reported by the caller's own path
                            fetched.append([])
                        if stopped_here and not queue:
                            # Let the reads already in flight finish, then stop.
                            for future in pending:
                                try:
                                    fetched.append(future.result())
                                except Exception:  # noqa: BLE001
                                    fetched.append([])
                            pending = []
                            break
                if stopped_here:
                    for address, _depth in to_read[len(fetched):]:
                        seen_addresses.discard(_address_key(client, address))
                    to_read = to_read[: len(fetched)]
                    _stop(
                        clock,
                        f"the trace stopped at its {int(getattr(clock, 'seconds', 0))}-second budget mid-walk, "
                        f"after reading {len(fetched)} address(es) at depth {depth_reached}; "
                        "everything above this line was read",
                    )
            else:
                # One provider call per address, one address at a time: the
                # clock has to be read between them. Checking only at the depth
                # boundary let a single level of a busy root run for minutes
                # past its budget before anyone noticed.
                fetched = []
                stopped_here = False
                for address, _depth in to_read:
                    if _spent(clock):
                        stopped_here = True
                        break
                    fetched.append(client.get_transfer_logs_for_participant(address, from_block, to_block))
                if stopped_here:
                    # The addresses after this point were queued, not read, so
                    # they come back out of the coverage count before it is
                    # reported: a wallet nobody asked the chain about is not a
                    # wallet this trace covered.
                    for address, _depth in to_read[len(fetched):]:
                        seen_addresses.discard(_address_key(client, address))
                    to_read = to_read[: len(fetched)]
                    _stop(
                        clock,
                        f"the trace stopped at its {int(getattr(clock, 'seconds', 0))}-second budget mid-walk, "
                        f"after reading {len(fetched)} address(es) at depth {depth_reached}; "
                        "everything above this line was read",
                    )

            if clock is not None and getattr(clock, "expired", False):
                _stop(
                    clock,
                    f"the trace stopped at its {int(getattr(clock, 'seconds', 0))}-second budget at depth {depth}, "
                    f"after reading {len(seen_addresses)} address(es); everything above this line was read",
                )
            # What this trace has read, in the units the budget is counted in:
            # logs and addresses. The walk asks about this before it asks about
            # the clock, so a wide window stops in the same place on every run
            # instead of wherever the provider happened to be slow.
            _record_work(clock, logs=len(seen_logs), addresses=len(seen_addresses))
            for (address, depth), participant_logs in zip(to_read, fetched):
                for log in participant_logs:
                    log["analysisDepth"] = depth
                    remember_log(seen_logs, client.log_tx_hash(log), int(log["logIndex"]), log)
                    for neighbor in extract_transfer_neighbors(log):
                        neighbor_key = _address_key(client, neighbor)
                        discovered.add(neighbor_key)
                        if depth >= max_depth:
                            continue
                        if neighbor_key in seen_addresses or neighbor_key in queued:
                            continue
                        existing = next_level.get(neighbor_key)
                        value = transfer_value(log)
                        if existing is None:
                            next_level[neighbor_key] = (neighbor, depth + 1, value)
                        else:
                            next_level[neighbor_key] = (existing[0], existing[1], existing[2] + value)

            if clock is not None and getattr(clock, "stopped_reason", ""):
                break
            remaining = budget - len(seen_addresses)
            if remaining <= 0:
                if next_level:
                    warnings.append(
                        f"{len(next_level)} counterparties at depth {depth_reached + 1} were not fetched: the trace address cap is {budget}"
                    )
                break
            ordered = sorted(next_level.values(), key=lambda item: item[2], reverse=True)
            if len(ordered) > remaining:
                warnings.append(
                    f"kept the {remaining} highest-value of {len(ordered)} counterparties at depth {depth_reached + 1}; "
                    f"the other {len(ordered) - remaining} were not fetched"
                )
                ordered = ordered[:remaining]
            frontier = [(address, depth) for address, depth, _ in ordered]
            for address, depth, _ in ordered:
                queued.add(_address_key(client, address))

        followed_native: list[DecodedTransferEvent] = []
        if skipped_contracts and bool(getattr(client.settings, "value_following_through_contracts", False)):
            _follow_value_through_contracts(
                client=client,
                chain=chain,
                seen_logs=seen_logs,
                skipped_contracts=skipped_contracts,
                from_block=from_block,
                to_block=to_block,
                discovered=discovered,
                warnings=warnings,
                native_provider=self.native_provider,
                native_events_out=followed_native,
            )

        logs = sorted(seen_logs.values(), key=lambda item: (int(item["blockNumber"]), int(item["logIndex"])))
        if len(logs) > max_logs:
            # Same rule as the per-address cap: keep the largest transfers, and
            # say how much was left out rather than silently cutting the tail.
            kept = _largest_by_transfer_value(logs, max_logs)
            dropped = len(logs) - len(kept)
            warnings.append(
                f"log cap of {max_logs} reached: kept the largest {max_logs} transfers and dropped {dropped} of {len(logs)}"
            )
            logs = sorted(kept, key=lambda item: (int(item["blockNumber"]), int(item["logIndex"])))
        stopped_reason = str(getattr(clock, "stopped_reason", "") or "")
        stopped_note = str(getattr(clock, "stopped_note", "") or "")
        if stopped_note and stopped_note not in warnings:
            warnings.append(stopped_note)
        return IngestionResult(
            followed_native_events=followed_native,
            raw_logs=logs,
            warnings=warnings,
            queried_addresses=set(seen_addresses),
            discovered_addresses=set(discovered),
            depth_reached=depth_reached,
            stopped_reason=stopped_reason,
            stopped_note=stopped_note,
        )


VALUE_FOLLOW_TOLERANCE = 0.02
VALUE_FOLLOW_MAX_OUTFLOWS = 25
VALUE_FOLLOW_MAX_HOPS = 3


NATIVE_TOKEN = "native"

# The sentence the native read writes when it found nothing on its own. Kept as a
# constant because a later stage has to find it again and correct it.
NATIVE_NONE_PREFIX = "The native ETH read found no movements of the chain's own coin in blocks "


def _native_none_corrected(warning: str, followed: int) -> str:
    """The native read's "found nothing" sentence, made true beside a conversion.

    The native walk genuinely found nothing; the movements came from following the
    value through a contract that converted the asset. Both facts belong in one
    sentence, because printed as two they contradict each other.
    """

    head = str(warning).split(";")[0].rstrip(". ")
    return (
        f"{head}. The {followed} native movement(s) in this case came from following the value through a "
        "contract that converted the asset, not from that read; the token transfers above are the case."
    )


def _native_parts(row: dict[str, Any]) -> dict[str, Any] | None:
    """One native value movement as a transfer part, or None."""

    try:
        amount = int(row.get("value_wei") or 0)
    except (TypeError, ValueError):
        return None
    sender = str(row.get("from") or "").lower()
    recipient = str(row.get("to") or "").lower()
    if not sender or not recipient or amount <= 0:
        return None
    return {
        "token": NATIVE_TOKEN,
        "amount": amount,
        "from": sender,
        "to": recipient,
        "tx": str(row.get("tx_hash") or "").lower(),
    }


def match_conversion_hop(
    incoming: dict[str, Any],
    contract: str,
    parts: list[dict[str, Any]],
    *,
    tolerance: float = VALUE_FOLLOW_TOLERANCE,
    limit: int = VALUE_FOLLOW_MAX_OUTFLOWS,
) -> list[dict[str, Any]]:
    """What the contract sent out in the transaction that took the value in.

    The price is observed rather than looked up: in the transaction where the
    contract received the value, the other side of that same transaction is what
    it converted to. No oracle, no price feed, nothing to be stale - the pairing
    is the venue's own quote, executed. That matters because a swap hop changes
    the asset: USDC arrives at Swerve and ETH leaves it, so a same-asset amount
    match cannot cross the hop at all.

    The tolerance applies to the inflow that identifies the transaction, not to
    the outflow, because the outflow's size is a fact of that transaction.
    """

    key = contract.lower()
    token = str(incoming.get("token") or "").lower()
    amount = float(incoming.get("amount") or 0)
    if not key or amount <= 0:
        return []

    # The transaction is identified by the incoming transfer's own hash. Looking
    # for the arrival again among the contract's logs cannot work for the case
    # this exists for - USDC in, ETH out - because the arrival is a token row and
    # the outflow is native, and a contract's own logs need not carry the arrival
    # at all. The hash is already on the incoming part, and it is the one fact
    # that cannot be ambiguous: it is the transaction the value entered by.
    incoming_tx = str(incoming.get("tx") or "").lower()
    if incoming_tx:
        in_tx = [part for part in parts if str(part.get("tx") or "").lower() == incoming_tx]
        outflows = []
        for part in in_tx:
            if part.get("from") != key or part.get("to") == key:
                continue
            # A leg of the same token that the amount match already refused is
            # another user of the contract inside the same transaction, not this
            # value carried on. A leg of a different token is the conversion, and
            # that is what this hop is for.
            same_token = bool(token) and str(part.get("token") or "").lower() == token
            if same_token and abs(float(part.get("amount") or 0) - amount) > tolerance * amount:
                continue
            outflows.append(part)
        if outflows:
            seen: set[tuple[str, str, Any]] = set()
            unique: list[dict[str, Any]] = []
            for part in outflows:
                signature = (str(part.get("token") or ""), str(part.get("to") or ""), part.get("amount"))
                if signature in seen:
                    continue
                seen.add(signature)
                unique.append(part)
            return sorted(unique, key=lambda part: float(part.get("amount") or 0), reverse=True)[:limit]
        return []

    # No hash on the incoming part: fall back to finding the arrival by amount.
    by_tx: dict[str, list[dict[str, Any]]] = {}
    for part in parts:
        tx = str(part.get("tx") or "").lower()
        if tx:
            by_tx.setdefault(tx, []).append(part)

    best: tuple[float, list[dict[str, Any]]] | None = None
    for tx, rows in by_tx.items():
        arrivals = [
            row
            for row in rows
            if row["to"] == key and (not token or str(row["token"]).lower() == token)
        ]
        if not arrivals:
            continue
        nearest = min(arrivals, key=lambda row: abs(float(row["amount"]) - amount))
        if abs(float(nearest["amount"]) - amount) > tolerance * amount:
            continue
        outflows = [row for row in rows if row.get("from") == key and row["to"] != key]
        if not outflows:
            continue
        distance = abs(float(nearest["amount"]) - amount)
        if best is None or distance < best[0]:
            best = (distance, outflows)

    if best is None:
        return []
    return sorted(best[1], key=lambda row: float(row["amount"]), reverse=True)[:limit]


def _follow_value_through_contracts(
    *,
    client: Any,
    chain: str,
    seen_logs: dict[tuple[str, int], dict[str, Any]],
    skipped_contracts: list[tuple[str, int]],
    from_block: int,
    to_block: int,
    discovered: set[str],
    warnings: list[str],
    native_provider: Any = None,
    native_events_out: list[Any] | None = None,
) -> None:
    """Follow the value through a contract the walk refused, by amount match.

    The walk skips a contract met below the root because the address-scoped query
    would answer with the contract's own transfers: on a pool that is every user
    of the pool, drawn as the money trail. This reads the contract's transfers in
    the window instead and keeps only those carrying on what arrived - same token,
    amount within two percent, nearest first - so one hop through a pool adds the
    transfers that continue the value rather than the pool's customer list.

    Capped at three contract hops and twenty-five matching outflows per hop, and
    every hop it follows is named in the warnings, because a reader has to know
    which edges were found by amount match rather than by wallet.
    """

    hops = 0
    queue = list(skipped_contracts)
    followed: set[str] = set()
    incoming_by: dict[str, dict[str, Any]] = {}
    while queue and hops < VALUE_FOLLOW_MAX_HOPS:
        address, depth = queue.pop(0)
        key = address.lower()
        if key in followed:
            continue
        followed.add(key)

        incoming = incoming_by.get(key)
        if incoming is None:
            for log in seen_logs.values():
                parts = erc20_transfer_parts(log)
                if parts is None or parts["to"].lower() != key:
                    continue
                if incoming is None or parts["amount"] > incoming["amount"]:
                    incoming = parts
        if incoming is None:
            continue

        try:
            candidates = client.get_transfer_logs_for_contract(address, from_block, to_block)
        except Exception:  # noqa: BLE001 - a refused read is reported, not raised
            warnings.append(
                f"{address} is a contract and its transfers could not be read, so the value that reached it was "
                "not followed through it."
            )
            continue

        parsed = [parts for parts in (erc20_transfer_parts(log) for log in candidates) if parts]
        matched = match_value_outflows(incoming, parsed)
        if not matched:
            # The asset may have changed at this contract - USDC in, ETH out on a
            # swap - so the same-asset match finds nothing. The conversion is
            # observed, not quoted: the transaction that took the value in is the
            # one whose other side carries it on.
            native_parts: list[dict[str, Any]] = []
            native_events: list[Any] = []
            native_status = ""
            supports = getattr(native_provider, "supports", None)
            if native_provider is not None and (not callable(supports) or supports(chain)):
                try:
                    # One read, through the cache: asking _fetch here and then
                    # events_for again for the same address spent the provider's
                    # calls twice, which on a three-a-second tier is a throttle.
                    native_events, native_fetch = native_provider.events_for(
                        address, chain, from_block, to_block, depth=depth
                    )
                    native_parts = [part for part in (_native_parts(row) for row in native_fetch.rows) if part]
                    native_status = native_fetch.status
                except Exception:  # noqa: BLE001 - a refused read is reported below
                    native_parts = []
                    native_events = []
                    native_status = HISTORY_READ_ERROR
            converted = match_conversion_hop(incoming, address, parsed + native_parts)
            if converted:
                # The other side of the swap is where the value went, so it is the
                # next thing to follow: the events that carry it are recorded, and
                # a contract among them goes back on the queue for another hop.
                # The hop is stamped at the contract's own depth. Following the
                # value is what keeps the trail alive where the neighbourhood
                # would have stopped, so the hop does not spend the case's depth
                # budget: stamping it one deeper closed the trail at exactly the
                # edge a buyer cares about.
                if native_provider is not None and native_events_out is not None:
                    events = native_events
                    wanted = {
                        (part["to"].lower(), int(part["amount"]))
                        for part in converted
                        if part["token"] == NATIVE_TOKEN
                    }
                    for event in events:
                        # Compared in wei on both sides. The event's amount is the
                        # chain's own coin as a float, and a float loses the low
                        # digits of anything above about 0.009 ETH, so a 37.75 ETH
                        # movement never met the wei it was matched against.
                        if (event.to_address.lower(), int(event.value_raw)) in wanted:
                            native_events_out.append(event)
                wallets = sorted({part["to"] for part in converted if part.get("to")})
                warnings.append(
                    f"{address} is a contract that converted the asset: in the transaction that took the value "
                    f"in, it sent out {', '.join(part['token'] if part['token'] == NATIVE_TOKEN else part['token'] for part in converted[:3])} "
                    f"to {len(wallets)} address(es), followed by the transaction's own pairing rather than a price "
                    "feed. Those addresses are the other side of the swap, not a wallet-to-wallet transfer."
                )
                for part in converted:
                    wallet = str(part.get("to") or "")
                    if not wallet:
                        continue
                    discovered.add(wallet.lower())
                    incoming_by[wallet.lower()] = part
                    if hops + 1 < VALUE_FOLLOW_MAX_HOPS:
                        queue.append((wallet, depth + 1))
                hops += 1
                continue
        if not matched:
            # A read that did not finish is not an answer. A rate limit used to
            # arrive here as "no transfer out of it carries on the value", which
            # is a negative claim about the trail made from a read that never
            # happened; it now says the read is unavailable and stops there.
            if native_status and native_status not in (HISTORY_COMPLETE, HISTORY_PAGE_CAP):
                warnings.append(
                    f"{address} is a contract whose own coin could not be read in this window ({native_status}), "
                    "so whether the value left it as the chain's own coin is unknown. The trail is not reported "
                    "as ended here."
                )
                continue
            warnings.append(
                f"{address} is a contract: no transfer out of it in this window carries on the value that arrived, "
                "so the trail stops there."
            )
            continue

        by_key = {}
        for log, parts in zip(candidates, (erc20_transfer_parts(log) for log in candidates)):
            if parts is None:
                continue
            by_key.setdefault((parts["token"], parts["amount"], parts["to"]), log)
        for parts in matched:
            log = by_key.get((parts["token"], parts["amount"], parts["to"]))
            if log is None:
                continue
            log["analysisDepth"] = depth + 1
            remember_log(seen_logs, client.log_tx_hash(log), int(log["logIndex"]), log)
            discovered.add(parts["to"].lower())
        hops += 1
        warnings.append(
            f"{address} is a contract: followed {len(matched)} transfer(s) out of it by amount match rather than by "
            "wallet, carrying on the value that arrived."
        )

    # The cap is hard, and hitting it is said out loud: a trail that stops at a
    # hop nobody can see is indistinguishable from a trail that ends there.
    still_queued = [item for item in queue if item[0].lower() not in followed]
    if still_queued:
        warnings.append(
            f"value-following stopped at its {VALUE_FOLLOW_MAX_HOPS}-hop cap with {len(still_queued)} address(es) "
            "still to follow: the trail may continue below this line."
        )


def _spent(clock: Any) -> bool:
    """Whether the trace has done all the work it may.

    Work first: logs and addresses are a fact about the window and the chain, so
    the same case stops in the same place. The wall clock stays as a hard ceiling
    for a provider that never answers, and it is checked second so it can only
    ever cut a trace that the work budget would have cut anyway.
    """

    if clock is None:
        return False
    if bool(getattr(clock, "exhausted", False)):
        return True
    return bool(getattr(clock, "expired", False))


def _record_work(clock: Any, *, logs: int | None = None, addresses: int | None = None) -> None:
    record = getattr(clock, "set_work", None)
    if callable(record):
        record(logs=logs, addresses=addresses)


def _stop(clock: Any, note: str) -> None:
    """Record on the shared clock that this walk stopped itself.

    The clock is the one object both walks and the caller already hold, so the
    reason travels back without changing the two-argument shape a stub ingestion
    keeps. The first stop wins: a later walk must not overwrite the reason.
    """

    if clock is None or getattr(clock, "stopped_reason", ""):
        return
    setattr(clock, "stopped_reason", "time")
    setattr(clock, "stopped_note", note)


def _other_side(event: DecodedTransferEvent, address: str) -> str:
    """The counterparty of ``event`` from ``address``'s side, lowercased."""

    key = address.lower()
    if event.from_address.lower() == key:
        return event.to_address.lower()
    return event.from_address.lower()


def _address_key(client: object, address: str) -> str:
    """One canonical key per wallet, whichever form the address arrived in.

    Neighbours come off a Transfer topic as 20-byte hex while the root arrives
    as a TRON ``T...`` address, so without this the same wallet is queued and
    queried twice under two keys.
    """

    normalize = getattr(client, "normalize_address", None)
    if callable(normalize):
        try:
            return str(normalize(address)).lower()
        except Exception:  # a malformed topic should not stop the trace
            pass
    return str(address).lower()


def _client_truncations(client: object) -> list[Any]:
    take = getattr(client, "take_truncations", None)
    return list(take()) if callable(take) else []


def transfer_value(log: dict[str, Any]) -> int:
    try:
        return int(str(log.get("data", "0x0")), 16)
    except (TypeError, ValueError):
        return 0


def _ordered_logs(logs: Any) -> list[dict[str, Any]]:
    """The logs in chain order, with a tie-break that cannot depend on a provider.

    Two transfers in the same block at the same log index cannot exist on one
    chain, so the third key only ever separates logs that came from different
    readers of the same window. Without it the frontier's insertion order - and
    so which wallet the case expanded first - was a function of which provider
    answered which batch, and the same case could read differently twice.
    """

    return sorted(
        logs,
        key=lambda item: (
            int(item.get("blockNumber", 0)),
            int(item.get("logIndex", 0)),
            str(item.get("transactionHash", "")).lower(),
        ),
    )


def _largest_by_transfer_value(logs: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    ordered = sorted(logs, key=transfer_value, reverse=True)
    return ordered[:limit]


def _client_warnings(client: object) -> list[str]:
    take = getattr(client, "take_warnings", None)
    return list(take()) if callable(take) else []


def _contract_skip_note(address: str, family: str) -> str:
    """What the walk did when it met a contract, in that chain's own terms.

    The TRON sentence was printed on Ethereum cases, where it was wrong twice: it
    named a chain the reader was not on, and it said the address's transfers were
    not read while the same report ranked that address, scored it and gave it a
    role - because on EVM the address arrives in the transfer logs, and it is the
    address-scoped walk past it that is skipped, not the address itself.
    """

    if family == "tron":
        return (
            f"{address} is a contract, not a wallet: a TRON trace follows wallets, so its transfers were "
            "not read and nothing below it is traced."
        )
    return (
        f"{address} is a contract, so it was not walked as a wallet: its own transfer history was not read "
        "and nothing below it is traced. It still appears where the transfers already read put it, and it is "
        "ranked on those."
    )
def erc20_transfer_parts(log: dict[str, Any]) -> dict[str, Any] | None:
    """Token, amount and recipient of one ERC-20 transfer log, or None."""

    topics = log.get("topics") or []
    if len(topics) < 3:
        return None
    try:
        amount = int(str(log.get("data") or "0x0"), 16)
    except (TypeError, ValueError):
        return None
    return {
        "token": str(log.get("address") or "").lower(),
        "amount": amount,
        "from": "0x" + str(topics[1]).removeprefix("0x")[-40:],
        "to": "0x" + str(topics[2]).removeprefix("0x")[-40:],
        "tx": str(log.get("transactionHash") or "").lower(),
    }


def match_value_outflows(
    incoming: dict[str, Any],
    candidates: list[dict[str, Any]],
    *,
    tolerance: float = VALUE_FOLLOW_TOLERANCE,
    limit: int = VALUE_FOLLOW_MAX_OUTFLOWS,
) -> list[dict[str, Any]]:
    """The transfers that carry on the value that arrived, not everything the contract did.

    A pool's transfers in one window are every user of that pool, so expanding it
    wholesale draws a customer list and calls it a money trail. The value that
    arrived is the constraint: same token, amount within tolerance, nearest first.
    """

    token = str(incoming.get("token") or "").lower()
    amount = float(incoming.get("amount") or 0)
    if not token or amount <= 0:
        return []
    matched = [
        candidate
        for candidate in candidates
        if str(candidate.get("token") or "").lower() == token
        and float(candidate.get("amount") or 0) > 0
        and abs(float(candidate["amount"]) - amount) <= tolerance * amount
    ]
    matched.sort(key=lambda candidate: abs(float(candidate["amount"]) - amount))
    return matched[:limit]


def remember_log(seen_logs: dict[tuple[str, int], dict[str, Any]], tx_hash: str, log_index: int, log: dict[str, Any]) -> None:
    key = (tx_hash, log_index)
    existing = seen_logs.get(key)
    if existing is None or int(log.get("analysisDepth", 0)) < int(existing.get("analysisDepth", 0)):
        seen_logs[key] = log


def extract_transfer_neighbors(log: dict[str, Any]) -> list[str]:
    topics = log.get("topics", [])
    if len(topics) < 3:
        return []
    neighbors = []
    for topic in (topics[1], topics[2]):
        normalized = str(topic).removeprefix("0x")
        if len(normalized) == 64:
            neighbors.append("0x" + normalized[-40:])
    return neighbors

def native_warning(*, status: str, raw_logs: int, requested_from: int, native_to: int) -> str:
    """What to say when the native read added nothing to this case.

    The first version led with "No token transfers in this window" whenever the
    provider refused the native read, whatever the token read had found. On the
    Swerve corpus case that sentence was printed under a graph built from 88
    decoded transfers, and the corpus scorer then recorded the miss as "the token
    read returned nothing", which is the opposite of what happened. A case that
    already has transfers says which read failed, and says only that.
    """

    # Any read that did not finish is unavailable, not empty: a rate limit used to
    # fall through to "found no movements", which is a claim about the trail made
    # from a read that never happened.
    if status not in (HISTORY_COMPLETE, HISTORY_PAGE_CAP):
        why = "rate-limited that read" if status == HISTORY_RATE_LIMITED else "refused that read"
        if raw_logs:
            return (
                f"The chain's own coin could not be read in blocks {requested_from}-{native_to}: the provider "
                f"{why}. The token transfers above are the case, and any value total here is a floor rather "
                "than a whole."
            )
        return (
            "No token transfers in this window, and the native ETH read could not be completed: the "
            f"provider {why}. An empty trace here may be a read that failed rather than a quiet window."
        )
    if raw_logs:
        # The token read found transfers, so this window is not empty and the
        # "nothing here" sentence was a lie printed under a full case: it told a
        # buyer their trace had found nothing while the page above it showed 46
        # nodes and a ranked list. What is true is narrower - the native pass
        # added nothing to a case that is made of tokens.
        return (
            f"{NATIVE_NONE_PREFIX}{requested_from}-{native_to}; the token transfers above are the case."
        )
    return (
        f"No token transfers and no native ETH movements involving this address in blocks "
        f"{requested_from}-{native_to}."
    )
