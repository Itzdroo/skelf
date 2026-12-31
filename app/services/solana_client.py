"""Solana (SPL) trace client.

Solana has no ``eth_getLogs`` and no Transfer event with an indexed sender and
recipient. What it has is a transaction whose metadata states, per account, the
token balance before and after. That is a stronger fact than an instruction
list: a routed swap moves value through three programs, and only the deltas say
what actually left a wallet. So a transfer here is derived from balances.

Where the chain genuinely differs, and what is done about it:

* **A slot is the block.** Solana slots are 400ms and the RPC answers in them,
  so a block range is a slot range and ``default_block_window`` on this chain is
  that same 24 seconds in slots.
* **A transaction can move a mint between more than two accounts.** Balances say
  who lost and who gained, not which instruction paired them. Where a mint has
  exactly one account losing and one gaining, the pair is a fact. Where it does
  not, this client refuses to invent a pairing: it reports the transaction as a
  warning and leaves the value out of the graph, because a wrong edge in a case
  file is worse than a gap that says so.
* **Token symbols are not on the transfer.** Decimals come with the balance; the
  symbol comes from Helius's asset API, and a mint whose asset cannot be read is
  reported by its own address rather than given a guess.
* **Native SOL is lamports.** The fee payer's lamport delta carries the fee as
  well as the transfer, so the fee is added back before the delta is read.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from app.core.addressing import SOLANA_CODEC
from app.core.exceptions import RpcQueryError
from app.models.schemas import TokenMetadata
from app.services.web3_client import TRANSFER_TOPIC, normalize_hex

logger = logging.getLogger(__name__)

LAMPORTS_PER_SOL = 1_000_000_000
NATIVE_SENTINEL = "solana-native-sol"
# The wrapped-SOL mint, which is the one mint whose symbol everybody knows.
WSOL_MINT = "So11111111111111111111111111111111111111112"

RPC_TIMEOUT_SECONDS = 25.0
MAX_SIGNATURE_PAGES = 6
SIGNATURES_PER_PAGE = 1000
# A window this narrow is read block by block instead of by paging a wallet's
# signature history, which is newest-first and cannot reach a case from months
# ago: 21 slots is 21 getBlock calls and every transaction in them is checked.
BLOCK_SCAN_SLOTS = 64


def _ui_raw(balance: dict[str, Any] | None) -> int:
    if not balance:
        return 0
    amount = (balance.get("uiTokenAmount") or {}).get("amount")
    try:
        return int(amount)
    except (TypeError, ValueError):
        return 0


def token_deltas(meta: dict[str, Any]) -> dict[tuple[int, str], dict[str, Any]]:
    """Per (account index, mint): what the account held before and after.

    Keyed by account index rather than owner because one owner can hold the same
    mint in two token accounts, and those two are different balances.
    """

    pre = {(b.get("accountIndex"), b.get("mint")): b for b in meta.get("preTokenBalances") or []}
    post = {(b.get("accountIndex"), b.get("mint")): b for b in meta.get("postTokenBalances") or []}
    deltas: dict[tuple[int, str], dict[str, Any]] = {}
    for key in set(pre) | set(post):
        before, after = pre.get(key), post.get(key)
        reference = after or before or {}
        deltas[key] = {
            "mint": key[1],
            "owner": reference.get("owner") or "",
            "decimals": int((reference.get("uiTokenAmount") or {}).get("decimals") or 0),
            "delta": _ui_raw(after) - _ui_raw(before),
        }
    return deltas


def native_deltas(meta: dict[str, Any], account_keys: list[str]) -> dict[str, int]:
    """Lamport movement per account, with the fee given back to the payer.

    The payer's balance drops by the transfer plus the fee, and the fee is not a
    transfer to anybody, so adding it back is what keeps a 5000-lamport fee from
    reading as money that moved.
    """

    before = meta.get("preBalances") or []
    after = meta.get("postBalances") or []
    fee = int(meta.get("fee") or 0)
    movements: dict[str, int] = {}
    for index, key in enumerate(account_keys):
        if index >= len(before) or index >= len(after):
            continue
        movements[key] = int(after[index]) - int(before[index])
    if account_keys and account_keys[0] in movements:
        movements[account_keys[0]] += fee
    return movements


def transfers_from_transaction(result: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """The transfers one transaction made, as rows, plus what could not be read.

    A row is emitted only where the movement is unambiguous: one account losing a
    mint and one gaining it. Everything else is a warning naming the transaction,
    because a pairing invented from balances would be a guess in a case file.
    """

    if not result or result.get("meta") is None:
        return [], []
    meta = result["meta"]
    if meta.get("err") is not None:
        # A failed transaction moved nothing: the balances are unchanged and the
        # fee is the only movement, which is not a transfer.
        return [], []
    slot = int(result.get("slot") or 0)
    signature = str(result.get("transaction", {}).get("signatures", [""])[0])
    block_time = result.get("blockTime")
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []

    by_mint: dict[str, list[dict[str, Any]]] = {}
    for entry in token_deltas(meta).values():
        if entry["delta"] == 0 or not entry["owner"]:
            continue
        by_mint.setdefault(entry["mint"], []).append(entry)

    index = 0
    for mint, entries in by_mint.items():
        senders = [e for e in entries if e["delta"] < 0]
        receivers = [e for e in entries if e["delta"] > 0]
        if len(senders) != 1 or len(receivers) != 1:
            warnings.append(
                f"Transaction {signature} moved {mint} between {len(senders)} account(s) losing and "
                f"{len(receivers)} gaining it. Balances do not say which transfer went to which recipient, "
                "so this transaction is left out rather than paired by guess."
            )
            continue
        sender, receiver = senders[0], receivers[0]
        amount = min(-sender["delta"], receiver["delta"])
        rows.append(
            {
                "address": mint,
                "blockNumber": slot,
                "transactionHash": signature,
                "logIndex": index,
                "blockTimestamp": int(block_time or 0),
                "topics": [
                    TRANSFER_TOPIC,
                    SOLANA_CODEC.to_topic(sender["owner"]),
                    SOLANA_CODEC.to_topic(receiver["owner"]),
                ],
                "data": hex(amount),
                "solana": {
                    "from": sender["owner"],
                    "to": receiver["owner"],
                    "mint": mint,
                    "raw": amount,
                    "decimals": receiver["decimals"] or sender["decimals"],
                    "native": False,
                },
            }
        )
        index += 1

    account_keys = [k for k in (result.get("transaction", {}).get("message", {}).get("accountKeys") or [])]
    keys = [k.get("pubkey") if isinstance(k, dict) else str(k) for k in account_keys]
    movements = native_deltas(meta, keys)
    payers = {keys[0]} if keys else set()
    gainers = {key: value for key, value in movements.items() if value > 0}
    losers = {key: value for key, value in movements.items() if value < 0 and key not in payers}
    if len(losers) == 1 and len(gainers) == 1:
        (sender, sent), (receiver, received) = next(iter(losers.items())), next(iter(gainers.items()))
        amount = min(-sent, received)
        if amount > 0:
            rows.append(
                {
                    "address": NATIVE_SENTINEL,
                    "blockNumber": slot,
                    "transactionHash": signature,
                    "logIndex": index,
                    "blockTimestamp": int(block_time or 0),
                    "topics": [TRANSFER_TOPIC, SOLANA_CODEC.to_topic(sender), SOLANA_CODEC.to_topic(receiver)],
                    "data": hex(amount),
                    "solana": {
                        "from": sender,
                        "to": receiver,
                        "mint": NATIVE_SENTINEL,
                        "raw": amount,
                        "decimals": 9,
                        "native": True,
                    },
                }
            )
    return rows, warnings


class SolanaClient:
    """One Solana endpoint, asked the same questions the EVM and TRON clients answer."""

    address_codec = SOLANA_CODEC

    def __init__(self, settings: Any, rpc_url: str | None = None, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.rpc_url = rpc_url or getattr(settings, "solana_rpc_url", "") or ""
        if not self.rpc_url:
            raise RpcQueryError("No Solana RPC endpoint is configured for this deployment")
        self._session = session or requests.Session()
        self._warnings: list[str] = []
        self._symbol_cache: dict[str, str] = {}
        self._signature_cache: dict[tuple[str, int, int], list[dict[str, Any]]] = {}

    # -- surface the pipeline expects ---------------------------------------

    @property
    def max_block_range(self) -> int:
        return int(getattr(self.settings, "solana_max_slot_range", 500_000))

    @property
    def max_trace_addresses(self) -> int:
        return int(getattr(self.settings, "solana_max_trace_addresses", 40))

    def normalize_address(self, address: str) -> str:
        return self.address_codec.normalize(address)

    @staticmethod
    def log_tx_hash(log: dict[str, Any]) -> str:
        return str(log.get("transactionHash", ""))

    def ensure_connected(self) -> None:
        self._rpc("getHealth", [])

    def resolve_block_range(self, from_block: int, to_block: int | str) -> tuple[int, int]:
        start = int(from_block)
        end = self.head_block_number() if to_block in ("latest", None) else int(to_block)
        if end < start:
            raise RpcQueryError("to_block must be greater than or equal to from_block")
        return start, end

    def head_block_number(self) -> int:
        return int(self._rpc("getSlot", [{"commitment": "confirmed"}]))

    def is_contract(self, address: str) -> bool:
        # The native sentinel is this client's own label for lamports, not an
        # account the chain has ever heard of, and asking about it is an RPC
        # error rather than a false answer.
        if address == NATIVE_SENTINEL or not SOLANA_CODEC.is_valid(address):
            return False
        info = self._rpc("getAccountInfo", [address, {"encoding": "base64"}])
        value = (info or {}).get("value")
        return bool(value and value.get("executable"))

    def get_block_timestamp(self, block_number: int) -> int:
        value = self._rpc("getBlockTime", [int(block_number)])
        return int(value or 0)

    def take_warnings(self) -> list[str]:
        warnings, self._warnings = self._warnings, []
        return warnings

    # -- transfers ----------------------------------------------------------

    def get_transfer_logs_for_participant(self, participant_address: str, from_block: int, to_block: int) -> list[dict[str, Any]]:
        return self._transfers_in_window(participant_address, from_block, to_block)

    def get_transfer_logs_for_contract(self, contract_address: str, from_block: int, to_block: int) -> list[dict[str, Any]]:
        return self._transfers_in_window(contract_address, from_block, to_block)

    def get_transfer_logs_for_transaction(self, tx_hash: str) -> list[dict[str, Any]]:
        result = self._rpc(
            "getTransaction",
            [tx_hash, {"maxSupportedTransactionVersion": 0, "encoding": "jsonParsed"}],
        )
        rows, warnings = transfers_from_transaction(result or {})
        self._warnings.extend(warnings)
        return rows

    def _transfers_in_window(self, address: str, from_block: int, to_block: int) -> list[dict[str, Any]]:
        # Lamports have no mint account to ask about, and the sentinel is not a
        # base58 address the RPC would accept.
        if address == NATIVE_SENTINEL or not SOLANA_CODEC.is_valid(address):
            return []
        key = (address, int(from_block), int(to_block))
        if key in self._signature_cache:
            return [dict(row) for row in self._signature_cache[key]]
        if int(to_block) - int(from_block) + 1 <= BLOCK_SCAN_SLOTS:
            return self._transfers_by_block(address, int(from_block), int(to_block))
        rows: list[dict[str, Any]] = []
        before: str | None = None
        for _page in range(MAX_SIGNATURE_PAGES):
            params: dict[str, Any] = {"limit": SIGNATURES_PER_PAGE}
            if before:
                params["before"] = before
            page = self._rpc("getSignaturesForAddress", [address, params]) or []
            if not page:
                break
            oldest = int(page[-1].get("slot") or 0)
            for entry in page:
                slot = int(entry.get("slot") or 0)
                if slot < int(from_block) or slot > int(to_block):
                    continue
                if entry.get("err") is not None:
                    continue
                result = self._rpc(
                    "getTransaction",
                    [entry["signature"], {"maxSupportedTransactionVersion": 0, "encoding": "jsonParsed"}],
                )
                transaction_rows, warnings = transfers_from_transaction(result or {})
                self._warnings.extend(warnings)
                rows.extend(transaction_rows)
            if oldest < int(from_block):
                break
            before = page[-1]["signature"]
        rows.sort(key=lambda row: (int(row["blockNumber"]), int(row["logIndex"])))
        self._signature_cache[key] = [dict(row) for row in rows]
        return rows

    def _transfers_by_block(self, address: str, from_block: int, to_block: int) -> list[dict[str, Any]]:
        """Every transaction in the window that names this address.

        A wallet's signature list is newest-first and paged, so a case from
        months ago sits past the pages a bounded read can afford. A narrow window
        does not need that list at all: the slots are known, and a block names
        every account its transactions touched.
        """

        rows: list[dict[str, Any]] = []
        for slot in range(int(from_block), int(to_block) + 1):
            block = self._rpc(
                "getBlock",
                [
                    slot,
                    {
                        "transactionDetails": "full",
                        "rewards": False,
                        "maxSupportedTransactionVersion": 0,
                        "encoding": "jsonParsed",
                    },
                ],
            )
            if not block:
                # A skipped slot has no block, which is not an error.
                continue
            block_time = int(block.get("blockTime") or 0)
            for transaction in block.get("transactions") or []:
                keys = [
                    key.get("pubkey") if isinstance(key, dict) else str(key)
                    for key in (transaction.get("transaction", {}).get("message", {}).get("accountKeys") or [])
                ]
                if address not in keys:
                    continue
                result = {
                    "slot": slot,
                    "blockTime": block_time,
                    "meta": transaction.get("meta"),
                    "transaction": transaction.get("transaction"),
                }
                transaction_rows, warnings = transfers_from_transaction(result)
                self._warnings.extend(warnings)
                rows.extend(transaction_rows)
        rows.sort(key=lambda row: (int(row["blockNumber"]), int(row["logIndex"])))
        return rows

    def get_token_metadata(self, contract_address: str) -> TokenMetadata:
        if contract_address == NATIVE_SENTINEL:
            return TokenMetadata(contract_address=contract_address, symbol="SOL", decimals=9)
        symbol = self._symbol_cache.get(contract_address)
        decimals: int | None = None
        if symbol is None:
            asset = self._rpc("getAsset", {"id": contract_address})
            if isinstance(asset, dict):
                metadata = asset.get("content", {}).get("metadata") or {}
                symbol = metadata.get("symbol") or None
                token_info = asset.get("token_info") or {}
                decimals = token_info.get("decimals")
        if decimals is None:
            supply = self._rpc("getTokenSupply", [contract_address]) or {}
            decimals = (supply.get("value") or {}).get("decimals")
        if symbol is None:
            symbol = f"SPL {contract_address[:4]}"
        self._symbol_cache[contract_address] = symbol
        return TokenMetadata(
            contract_address=contract_address,
            symbol=symbol,
            decimals=int(decimals or 0),
        )

    # -- rpc ----------------------------------------------------------------

    def _rpc(self, method: str, params: Any) -> Any:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self._session.post(self.rpc_url, json=payload, timeout=RPC_TIMEOUT_SECONDS)
                if response.status_code == 429:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                response.raise_for_status()
                body = response.json()
            except requests.RequestException as exc:  # network, timeout, bad status
                last_error = exc
                time.sleep(0.4 * (attempt + 1))
                continue
            if "error" in body:
                raise RpcQueryError(
                    f"The Solana RPC refused {method}",
                    details={"method": method, "error": body["error"]},
                )
            return body.get("result")
        raise RpcQueryError(
            f"The Solana RPC could not answer {method}",
            details={"method": method, "error": str(last_error)},
        )
