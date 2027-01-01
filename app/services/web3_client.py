from __future__ import annotations

from collections.abc import Iterable
import json
import logging
import time
import urllib.request
from typing import Any

from web3 import Web3

from app.core.addressing import EVM_CODEC
from app.core.config import Settings
from app.core.exceptions import (
    AnalyzerError,
    InvalidRangeError,
    ProviderQuotaError,
    RpcConnectionError,
    RpcQueryError,
    provider_quota_exhausted,
)
from app.models.schemas import TokenMetadata
from app.services import quota_guard
from app.services.backoff import is_retryable_message, retry_with_backoff


TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

# Provider error fragments that mean "narrow the block range and try again"
# (Alchemy log-response caps, Infura 10k result limits, Ankr range limits, ...).
LOG_LIMIT_ERROR_MARKERS = (
    "more than",
    "response size",
    "query returned more",
    "range too large",
    "block range is too",
    "too many results",
    "limit exceeded",
    "exceed",
)
ERC721_TRANSFER_TOPIC = TRANSFER_TOPIC

# A provider's name, for logs and for the note in a payload. An endpoint URL
# carries the key, so the label is the only part of one that is ever written
# down. The order matters only where one name contains another.
PROVIDER_MARKERS = (
    ("alchemy", "Alchemy"),
    ("ankr", "Ankr"),
    ("infura", "Infura"),
    ("quicknode", "QuickNode"),
    ("quiknode", "QuickNode"),
    ("blockscout", "Blockscout"),
    # The public endpoints a deployment falls back to. Without a marker here
    # every one of them is written down as "custom", which is the same word the
    # app uses for an endpoint it has never heard of, so a log line saying
    # "custom refused the call" names nothing a reader can act on. dRPC is the
    # one that cost a diagnosis: it refused calls all evening and every log line
    # about it said "custom".
    ("drpc", "dRPC"),
    ("publicnode", "PublicNode"),
    ("llamarpc", "LlamaRPC"),
    ("flashbots", "Flashbots"),
    ("mevblocker", "MEV Blocker"),
    ("1rpc", "1RPC"),
    ("blastapi", "Blast API"),
    ("chainstack", "Chainstack"),
    ("tenderly", "Tenderly"),
    ("getblock", "GetBlock"),
    ("nodereal", "NodeReal"),
    ("blockpi", "BlockPI"),
    ("onfinality", "OnFinality"),
    ("cloudflare-eth", "Cloudflare"),
)

# How long the backup is asked first after the primary refuses a call. A
# provider that is down would otherwise cost its full retry backoff on every
# call of a trace; a minute is long enough to finish one trace and short enough
# that the next trace asks the primary again.
PRIMARY_REFUSAL_WINDOW_SECONDS = 60.0


def provider_label(url: str | None) -> str:
    """A name for the provider an endpoint belongs to, safe to log."""

    text = (url or "").lower()
    for marker, label in PROVIDER_MARKERS:
        if marker in text:
            return label
    return "custom" if text else "none"

def _decode_string(result: str) -> str | None:
    """A token symbol out of an eth_call result, in either ABI shape.

    MKR and a few others answer bytes32 where ERC-20 says string, so both shapes
    are read here rather than making the batch path the only one that fails on
    them. Anything unreadable returns None and the serial path decides.
    """

    try:
        raw = bytes.fromhex(result[2:] if result.startswith("0x") else result)
    except ValueError:
        return None
    if not raw:
        return None
    if len(raw) < 64:
        return raw.rstrip(b"\x00").decode("utf-8", "ignore").strip() or None
    offset = int.from_bytes(raw[0:32], "big")
    if offset + 32 > len(raw):
        return None
    length = int.from_bytes(raw[offset : offset + 32], "big")
    if length <= 0 or offset + 32 + length > len(raw):
        return None
    text = raw[offset + 32 : offset + 32 + length].decode("utf-8", "ignore").strip("\x00").strip()
    return text or None


ERC20_STRING_ABI: list[dict[str, Any]] = [
    {
        "constant": True,
        "inputs": [],
        "name": "symbol",
        "outputs": [{"name": "", "type": "string"}],
        "payable": False,
        "stateMutability": "view",
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "decimals",
        "outputs": [{"name": "", "type": "uint8"}],
        "payable": False,
        "stateMutability": "view",
        "type": "function",
    },
]

# The name function is its own ABI: the symbol ABI above deliberately carries only
# what the decoder needs, and calling name() through it fails before the call.
ERC20_NAME_ABI: list[dict[str, Any]] = [
    {
        "constant": True,
        "inputs": [],
        "name": "name",
        "outputs": [{"name": "", "type": "string"}],
        "payable": False,
        "stateMutability": "view",
        "type": "function",
    },
]

ERC20_BYTES32_SYMBOL_ABI: list[dict[str, Any]] = [
    {
        "constant": True,
        "inputs": [],
        "name": "symbol",
        "outputs": [{"name": "", "type": "bytes32"}],
        "payable": False,
        "stateMutability": "view",
        "type": "function",
    }
]

ERC721_NAME_ABI: list[dict[str, Any]] = [
    {
        "constant": True,
        "inputs": [],
        "name": "name",
        "outputs": [{"name": "", "type": "string"}],
        "payable": False,
        "stateMutability": "view",
        "type": "function",
    }
]


logger = logging.getLogger(__name__)


class EthereumClient:
    """EVM trace client: eth_getLogs over one chain's RPC endpoint.

    A deployment may name a second endpoint from a different company. It is
    asked only when the first refuses a call, and the ask is per call: a call
    every provider refuses fails the request the way a single provider's
    refusal always has, so a partly-read trace is never returned as a whole
    one.
    """

    address_codec = EVM_CODEC

    @property
    def max_block_range(self) -> int:
        return self.settings.max_block_range

    @property
    def max_trace_addresses(self) -> int:
        return self.settings.max_trace_addresses

    def normalize_address(self, address: str) -> str:
        return self.checksum_address(address)

    def __init__(
        self,
        settings: Settings,
        rpc_url: str | None = None,
        fallback_rpc_url: str | None = None,
    ) -> None:
        self.settings = settings
        self.rpc_url = rpc_url or settings.ethereum_rpc_url
        # A backup that is the same endpoint adds nothing, so it is dropped
        # rather than asked twice.
        self.fallback_rpc_url = (
            fallback_rpc_url if fallback_rpc_url and fallback_rpc_url != self.rpc_url else None
        )
        self._providers: list[tuple[str, Web3]] = [self._build_provider(self.rpc_url)]
        if self.fallback_rpc_url:
            self._providers.append(self._build_provider(self.fallback_rpc_url))
        # Free endpoints beside the keyed one, so no single quota is the ceiling.
        #
        # Probed on 1 January 2027 against the two calls a trace actually makes -
        # eth_blockNumber, then an address-less eth_getLogs over a block range:
        #   eth.drpc.org            both answer
        #   ethereum-rpc.publicnode.com  blockNumber answers; getLogs refuses a
        #                           topic-only query and asks for an address
        #   1rpc.io/eth             blockNumber answers; getLogs caps at 50 blocks,
        #                           which the range-splitting path handles
        #   eth.llamarpc.com        down: HTTP 525 on both
        # Only drpc serves the wallet read as written. The others are still worth
        # listing, because a refusal from the primary moves the next call here and
        # the splitting path turns a range cap into smaller ranges.
        # A URL that is already in the list is dropped: asking the same host twice
        # under two names spends two rate limits and buys nothing.
        seen_urls = {self.rpc_url, self.fallback_rpc_url}
        for extra in str(getattr(settings, "ethereum_rpc_urls", "") or "").split(","):
            url = extra.strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            self._providers.append(self._build_provider(url))
        self._active_provider = 0
        self._prefer_fallback_until = 0.0
        # Set by the pipeline when a trace has a budget; None means no deadline.
        self._deadline: float | None = None
        self._warnings: list[str] = []
        self._noted_providers: set[str] = set()
        self._timestamp_cache: dict[int, int] = {}
        self._token_cache: dict[str, TokenMetadata] = {}

    def _build_provider(self, url: str) -> tuple[str, Web3]:
        provider = Web3.HTTPProvider(
            url,
            request_kwargs={"timeout": self.settings.rpc_timeout_seconds},
        )
        return provider_label(url), Web3(provider)

    @property
    def w3(self) -> Web3:
        """The endpoint the call being made now is going to."""

        return self._providers[self._active_provider][1]

    @property
    def provider_names(self) -> list[str]:
        return [label for label, _ in self._providers]

    def ensure_connected(self) -> None:
        last_error: Exception | None = None
        for index, (label, w3) in enumerate(self._providers):
            self._active_provider = index
            try:
                _ = w3.eth.chain_id  # real round-trip RPC call; is_connected() silently returns False on HTTPS
            except Exception as exc:
                last_error = exc
                logger.info(
                    "rpc_provider_unavailable",
                    extra={
                        "event_name": "rpc_failure",
                        "action": "check provider connection",
                        "provider": label,
                        "error_type": type(exc).__name__,
                    },
                )
                continue
            if index > 0:
                self._note_fallback(label)
                self._prefer_fallback_until = time.monotonic() + PRIMARY_REFUSAL_WINDOW_SECONDS
            return
        if provider_quota_exhausted(str(last_error)):
            quota_guard.note_spent(self.provider_names[0] if self.provider_names else "")
            raise ProviderQuotaError(self.provider_names[0] if self.provider_names else "") from last_error
        logger.error(
            "rpc_call_failed",
            extra={
                "event_name": "rpc_failure",
                "action": "check provider connection",
                "error_type": type(last_error).__name__ if last_error else "Unknown",
            },
        )
        raise RpcConnectionError(
            "Could not reach RPC provider",
            details={"providers": self.provider_names, "error": str(last_error)},
        ) from last_error

    def checksum_address(self, address: str) -> str:
        try:
            return Web3.to_checksum_address(address)
        except Exception as exc:
            raise RpcQueryError("Invalid Ethereum address", details={"address": address}) from exc

    def resolve_block_range(self, from_block: int, to_block: int | str) -> tuple[int, int]:
        if to_block == "latest":
            latest = self._rpc_call(lambda: self.w3.eth.block_number, "fetch latest block number")
            end_block = int(latest)
        else:
            end_block = int(to_block)
        if end_block < from_block:
            raise InvalidRangeError(
                "to_block must be greater than or equal to from_block",
                details={"from_block": from_block, "to_block": end_block},
            )
        return from_block, end_block

    def get_transfer_logs_for_contract(self, contract_address: str, from_block: int, to_block: int) -> list[dict[str, Any]]:
        return self.get_logs(
            from_block=from_block,
            to_block=to_block,
            filter_address=self.checksum_address(contract_address),
            topics=[TRANSFER_TOPIC],
        )

    def get_transfer_logs_for_participant(self, participant_address: str, from_block: int, to_block: int) -> list[dict[str, Any]]:
        topic_address = address_to_topic(self.checksum_address(participant_address))
        outgoing = self.get_logs(from_block=from_block, to_block=to_block, topics=[TRANSFER_TOPIC, topic_address, None])
        incoming = self.get_logs(from_block=from_block, to_block=to_block, topics=[TRANSFER_TOPIC, None, topic_address])
        merged: dict[tuple[str, int], dict[str, Any]] = {}
        for log in outgoing + incoming:
            key = (self.log_tx_hash(log), int(log.get("logIndex", 0)))
            merged[key] = log
        return sorted(merged.values(), key=lambda item: (int(item.get("blockNumber", 0)), int(item.get("logIndex", 0))))

    def get_transfer_logs_for_transaction(self, tx_hash: str) -> list[dict[str, Any]]:
        receipt = self._rpc_call(lambda: self.w3.eth.get_transaction_receipt(tx_hash), "fetch transaction receipt")
        logs = []
        for log in receipt.get("logs", []):
            topics = [normalize_hex(topic) for topic in log.get("topics", [])]
            if topics and topics[0].lower() == TRANSFER_TOPIC:
                logs.append(normalize_log(log))
        return sorted(logs, key=lambda item: int(item.get("logIndex", 0)))

    def get_logs(
        self,
        *,
        from_block: int,
        to_block: int,
        topics: list[str | None],
        filter_address: str | None = None,
    ) -> list[dict[str, Any]]:
        logs: list[dict[str, Any]] = []
        for start, end in self._block_chunks(from_block, to_block):
            logs.extend(
                self._get_logs_in_range(
                    start_block=start,
                    end_block=end,
                    topics=topics,
                    filter_address=filter_address,
                )
            )
        return logs

    def _get_logs_in_range(
        self,
        *,
        start_block: int,
        end_block: int,
        topics: list[str | None],
        filter_address: str | None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "fromBlock": start_block,
            "toBlock": end_block,
            "topics": topics,
        }
        if filter_address is not None:
            params["address"] = filter_address
        try:
            chunk = self._rpc_call(lambda: self.w3.eth.get_logs(params), "fetch transfer logs")
        except RpcQueryError as exc:
            if start_block < end_block and self._is_log_limit_error(exc):
                midpoint = (start_block + end_block) // 2
                logger.info(
                    "log_range_split",
                    extra={"from_block": start_block, "to_block": end_block, "split_at": midpoint},
                )
                return self._get_logs_in_range(
                    start_block=start_block,
                    end_block=midpoint,
                    topics=topics,
                    filter_address=filter_address,
                ) + self._get_logs_in_range(
                    start_block=midpoint + 1,
                    end_block=end_block,
                    topics=topics,
                    filter_address=filter_address,
                )
            raise RpcQueryError(
                "The RPC provider could not return transfer logs for this block range. "
                "Try a narrower From/To block window and retry.",
                details={"from_block": start_block, "to_block": end_block, "error": str(exc.details.get("error", exc.message))},
            ) from exc
        return [normalize_log(log) for log in chunk]

    @staticmethod
    def _is_log_limit_error(exc: RpcQueryError) -> bool:
        text = f"{exc.message} {exc.details}".lower()
        return any(marker in text for marker in LOG_LIMIT_ERROR_MARKERS)

    def get_block_timestamp(self, block_number: int) -> int:
        if block_number in self._timestamp_cache:
            return self._timestamp_cache[block_number]
        block = self._rpc_call(lambda: self.w3.eth.get_block(block_number), "fetch block timestamp")
        timestamp = int(block.get("timestamp", 0))
        self._timestamp_cache[block_number] = timestamp
        return timestamp

    def get_token_metadata(self, contract_address: str) -> TokenMetadata:
        checksum = self.checksum_address(contract_address)
        cache_key = checksum.lower()
        if cache_key in self._token_cache:
            return self._token_cache[cache_key]

        read_symbol = self._read_symbol(checksum)
        symbol = read_symbol or f"TKN-{checksum[2:8]}"
        # A contract with no symbol may still say what it is called. That name is
        # the contract's own claim, so it travels as a name and never as a symbol:
        # the report attributes it rather than asserting it.
        name = None if read_symbol else self._read_name(checksum)
        decimals = self._read_decimals(checksum)
        metadata = TokenMetadata(contract_address=checksum, symbol=symbol, decimals=decimals, name=name)
        self._token_cache[cache_key] = metadata
        return metadata

    # A trace spent 45 of its 67 seconds in decode, and almost all of it was one
    # provider round trip per block timestamp and three per token, taken one
    # after another. These read the same answers in a few batched requests: one
    # batch is one request, so the provider sees a handful of calls per trace
    # instead of a hundred and thirty, and nothing here fans out into the rate
    # limit. A provider that will not take a batch falls back to the serial path
    # it has always used.
    BATCH_LIMIT = 40

    def _batch_post(self, calls: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
        """One JSON-RPC batch request, or None when the provider will not take it."""

        provider = getattr(self.w3, "provider", None)
        endpoint = getattr(provider, "endpoint_uri", None)
        if not endpoint:
            return None
        headers = {"content-type": "application/json", "accept": "application/json"}
        try:
            extra = provider.get_request_headers() if hasattr(provider, "get_request_headers") else None
            if isinstance(extra, dict):
                headers.update(extra)
        except Exception:  # noqa: BLE001 - headers are a nicety, not a requirement
            pass
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(calls).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=float(self.settings.rpc_timeout_seconds)) as response:
                body = json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - the caller falls back to serial reads
            logger.info("rpc_batch_refused error=%s", type(exc).__name__)
            return None
        if not isinstance(body, list) or len(body) != len(calls):
            logger.info("rpc_batch_unexpected_shape entries=%s", len(body) if isinstance(body, list) else "none")
            return None
        return body

    @staticmethod
    def _chunks(items: list[Any], size: int) -> Iterable[list[Any]]:
        for start in range(0, len(items), size):
            yield items[start : start + size]

    def prefetch_block_timestamps(self, block_numbers: Iterable[int]) -> None:
        """Fill the timestamp cache for every block in the window, in batches."""

        missing = [number for number in dict.fromkeys(block_numbers) if number not in self._timestamp_cache]
        if not missing:
            return
        for chunk in self._chunks(missing, self.BATCH_LIMIT):
            calls = [
                {"jsonrpc": "2.0", "id": index, "method": "eth_getBlockByNumber", "params": [hex(number), False]}
                for index, number in enumerate(chunk)
            ]
            body = self._batch_post(calls)
            if body is None:
                for number in chunk:
                    try:
                        self.get_block_timestamp(number)
                    except Exception:  # noqa: BLE001 - the serial path already reports its own failures
                        pass
                continue
            by_id = {entry.get("id"): entry for entry in body if isinstance(entry, dict)}
            for index, number in enumerate(chunk):
                result = (by_id.get(index) or {}).get("result") or {}
                raw_timestamp = result.get("timestamp", 0) or 0
                try:
                    # JSON-RPC answers in hex, so the string form is the normal
                    # one and the integer form is what a stub returns.
                    timestamp = int(raw_timestamp, 16) if isinstance(raw_timestamp, str) else int(raw_timestamp)
                except (TypeError, ValueError):
                    timestamp = 0
                if timestamp:
                    self._timestamp_cache[number] = timestamp

    def prefetch_token_metadata(self, contract_addresses: Iterable[str]) -> None:
        """Fill the token cache for every contract in the window, in batches.

        A token whose symbol or decimals cannot be read keeps the placeholder the
        serial path already gives it - a name by address and no amount - so a
        failed metadata call can never turn into a wrong number.
        """

        wanted = []
        for address in dict.fromkeys(contract_addresses):
            try:
                checksum = self.checksum_address(address)
            except Exception:  # noqa: BLE001 - an unreadable address is skipped, not fatal
                continue
            if checksum.lower() not in self._token_cache:
                wanted.append(checksum)
        if not wanted:
            return
        for chunk in self._chunks(wanted, max(1, self.BATCH_LIMIT // 2)):
            calls: list[dict[str, Any]] = []
            slots: list[tuple[int, str, str]] = []
            for index, checksum in enumerate(chunk):
                data_symbol = self._encode_call(ERC20_STRING_ABI, "symbol")
                data_decimals = self._encode_call(ERC20_STRING_ABI, "decimals")
                if data_symbol:
                    calls.append(
                        {
                            "jsonrpc": "2.0",
                            "id": len(calls),
                            "method": "eth_call",
                            "params": [{"to": checksum, "data": data_symbol}, "latest"],
                        }
                    )
                    slots.append((len(calls) - 1, checksum, "symbol"))
                if data_decimals:
                    calls.append(
                        {
                            "jsonrpc": "2.0",
                            "id": len(calls),
                            "method": "eth_call",
                            "params": [{"to": checksum, "data": data_decimals}, "latest"],
                        }
                    )
                    slots.append((len(calls) - 1, checksum, "decimals"))
            body = self._batch_post(calls) if calls else None
            if body is None:
                for checksum in chunk:
                    try:
                        self.get_token_metadata(checksum)
                    except Exception:  # noqa: BLE001
                        pass
                continue
            answers = {entry.get("id"): entry for entry in body if isinstance(entry, dict)}
            symbols: dict[str, str] = {}
            decimals: dict[str, int] = {}
            for index, checksum, field in slots:
                result = (answers.get(index) or {}).get("result")
                if not isinstance(result, str) or not result or result == "0x":
                    continue
                if field == "symbol":
                    decoded = _decode_string(result)
                    if decoded:
                        symbols[checksum.lower()] = decoded
                else:
                    try:
                        value = int(result, 16)
                    except (TypeError, ValueError):
                        continue
                    if 0 <= value <= 255:
                        decimals[checksum.lower()] = value
            for checksum in chunk:
                key = checksum.lower()
                if key in self._token_cache:
                    continue
                symbol = symbols.get(key)
                if symbol is None:
                    # Not read here: let the serial path try the bytes32 shape
                    # and the placeholder, rather than inventing a name.
                    try:
                        self.get_token_metadata(checksum)
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                self._token_cache[key] = TokenMetadata(
                    contract_address=checksum,
                    symbol=symbol,
                    decimals=decimals.get(key, 18),
                )

    @staticmethod
    def _encode_call(abi: list[dict[str, Any]], function: str) -> str | None:
        try:
            contract = Web3().eth.contract(abi=abi)
            return contract.encode_abi(function, args=[])
        except Exception:  # noqa: BLE001 - an encoding failure means the serial path decides
            return None

    def _read_name(self, contract_address: str) -> str | None:
        try:
            value = self._rpc_call(
                lambda: self.w3.eth.contract(address=contract_address, abi=ERC20_NAME_ABI)
                .functions.name()
                .call(),
                "read token name",
            )
        except Exception:
            return None
        if isinstance(value, bytes):
            return value.rstrip(b"\x00").decode("utf-8", errors="ignore")[:64] or None
        text = str(value)[:64] if value is not None else ""
        return text or None

    def _read_symbol(self, contract_address: str) -> str | None:
        # The contract is built inside the call, not before it: a call answered
        # by the backup provider has to read through the backup's endpoint.
        try:
            value = self._rpc_call(
                lambda: self.w3.eth.contract(address=contract_address, abi=ERC20_STRING_ABI)
                .functions.symbol()
                .call(),
                "read token symbol",
            )
        except Exception:
            try:
                value = self._rpc_call(
                    lambda: self.w3.eth.contract(address=contract_address, abi=ERC20_BYTES32_SYMBOL_ABI)
                    .functions.symbol()
                    .call(),
                    "read token bytes32 symbol",
                )
            except Exception:
                return None
        if isinstance(value, bytes):
            return value.rstrip(b"\x00").decode("utf-8", errors="ignore") or None
        return str(value)[:32] if value is not None else None

    def _read_decimals(self, contract_address: str) -> int:
        try:
            value = self._rpc_call(
                lambda: self.w3.eth.contract(address=contract_address, abi=ERC20_STRING_ABI)
                .functions.decimals()
                .call(),
                "read token decimals",
            )
            decimals = int(value)
            return decimals if 0 <= decimals <= 255 else 18
        except Exception:
            return 18

    def _block_chunks(self, from_block: int, to_block: int) -> Iterable[tuple[int, int]]:
        chunk_size = self.settings.block_chunk_size
        start = from_block
        while start <= to_block:
            end = min(to_block, start + chunk_size - 1)
            yield start, end
            start = end + 1

    def is_contract(self, address: str) -> bool:
        """True when the address holds code, so a contract root can be bounded.

        One eth_getCode is cheap next to the trace it protects, and it is the
        only way to tell a token contract from a wallet on this chain: the
        provider answers both with transfers.
        """

        try:
            code = self._rpc_call(
                lambda: self.w3.eth.get_code(self.w3.to_checksum_address(address)),
                "fetch address code",
            )
        except AnalyzerError as exc:
            # Fail open for the trace but never silently: a code read that fails
            # turns the contract-root window cap off, and the trace then spends
            # its whole budget on a root the cap would have refused.
            logger.warning(
                "contract_check_failed address=%s error=%s detail=%s",
                address,
                type(exc).__name__,
                str(getattr(exc, "message", exc))[:200],
            )
            return False
        return bool(code and code not in (b"", b"0x", "0x"))

    def set_deadline(self, deadline: float | None) -> None:
        """The instant this trace must stop by, from the pipeline's own budget.

        Without it the retry loop is bounded only by its attempt count: five
        attempts across two providers is up to 24 seconds per address, which on a
        case with thousands of addresses is how a trace that had a deadline still
        ran past two minutes.
        """

        self._deadline = deadline

    def _rpc_call(self, operation: Any, action: str) -> Any:
        from app.services import call_meter

        call_meter.count_call("rpc")
        last_error: Exception | None = None
        for index in self._provider_order():
            label, _w3 = self._providers[index]
            self._active_provider = index
            try:
                result = retry_with_backoff(
                    operation,
                    should_retry=lambda exc: is_retryable_message(str(exc)),
                    deadline=getattr(self, "_deadline", None),
                )
            except Exception as exc:
                last_error = exc
                logger.info(
                    "rpc_provider_refused",
                    extra={
                        "event_name": "rpc_fallback",
                        "action": action,
                        "provider": label,
                        "error_type": type(exc).__name__,
                    },
                )
                continue
            if index != 0:
                self._note_fallback(label)
                self._prefer_fallback_until = time.monotonic() + PRIMARY_REFUSAL_WINDOW_SECONDS
            return result
        # Every configured provider refused this call. A trace is never handed
        # back half-read: the request fails here, as it did with one provider.
        # An allowance that is spent is a different answer from a provider that
        # refused a call: it will refuse the next one too, so it carries its own
        # sentence and a cooldown rather than a retry loop's leftovers.
        if provider_quota_exhausted(str(last_error)):
            quota_guard.note_spent(self.provider_names[0] if self.provider_names else "")
            raise ProviderQuotaError(self.provider_names[0] if self.provider_names else "") from last_error
        self._prefer_fallback_until = 0.0
        logger.error(
            "rpc_call_failed",
            extra={
                "event_name": "rpc_failure",
                "action": action,
                "error_type": type(last_error).__name__ if last_error else "Unknown",
            },
        )
        raise RpcQueryError(
            f"RPC failed while attempting to {action}",
            details={"providers": self.provider_names, "error": str(last_error)},
        ) from last_error

    def _provider_order(self) -> list[int]:
        """Which endpoint answers this call first, and in what order.

        The primary is first unless it has just refused a call, in which case
        the backup is asked first for one short window so a provider that is
        down does not pay its retry backoff on every call of the same trace.
        Every call still needs an answer from one of them.
        """

        if len(self._providers) < 2:
            return [0]
        if time.monotonic() < self._prefer_fallback_until:
            return list(range(1, len(self._providers))) + [0]
        return list(range(len(self._providers)))

    def _note_fallback(self, label: str) -> None:
        """Say once per trace which provider answered after the primary refused."""

        if label in self._noted_providers:
            return
        self._noted_providers.add(label)
        primary = self._providers[0][0]
        self._warnings.append(
            f"Part of this trace was read through {label}, the backup RPC provider, because "
            f"{primary} refused those calls. Every call was answered by one provider or the other."
        )

    def take_warnings(self) -> list[str]:
        """Warnings collected during a trace, handed to the caller once."""

        collected, self._warnings = self._warnings, []
        self._noted_providers = set()
        return collected

    @staticmethod
    def log_tx_hash(log: dict[str, Any]) -> str:
        return normalize_hex(log.get("transactionHash", "0x"))


def normalize_log(log: Any) -> dict[str, Any]:
    item = dict(log)
    item["address"] = normalize_hex(item.get("address", "0x"))
    item["topics"] = [normalize_hex(topic) for topic in item.get("topics", [])]
    item["data"] = normalize_hex(item.get("data", "0x"))
    item["transactionHash"] = normalize_hex(item.get("transactionHash", "0x"))
    item["blockNumber"] = int(item.get("blockNumber", 0))
    item["logIndex"] = int(item.get("logIndex", 0))
    return item


def normalize_hex(value: Any) -> str:
    if isinstance(value, str):
        return value
    if hasattr(value, "hex"):
        text = value.hex()
        return text if text.startswith("0x") else f"0x{text}"
    if isinstance(value, int):
        return hex(value)
    return str(value)


def address_to_topic(address: str) -> str:
    return "0x" + address.lower().removeprefix("0x").rjust(64, "0")
