from __future__ import annotations

import pytest

from app.core.addressing import (
    TRON_CODEC,
    hex20_to_tron_address,
    is_tron_address,
    tron_address_to_hex20,
)
from app.core.chains import describe_chains, get_chain_config
from app.core.config import Settings
from app.core.exceptions import DecodeError
from app.models.schemas import AnalyzeRequest, DecodedTransferEvent, TokenMetadata
from app.services.decoder import TransferDecoder
from app.models.schemas import AnomalyFinding
from app.services.heuristics import ForensicsHeuristicsEngine, restore_display_addresses
from app.services.exit_hop import resolve_exit_hop
from app.services.tron_client import TronClient, stable_log_index


USDT_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
VICTIM = "TVvKwC3N8WVenMRjg7Wnx72rVaxsAkFXCe"
HOP = "TQwTswa4rQ4noJQtEdxCrZAAxKHFvBw5Bi"
LEAF = "TU4vEruvZwLLkSfV9bNw12EJTPvNr7Pvaa"
TRON_BURN = "T9yD14Nj9j7xAB4dbGeiX9h8unkKHxuWwb"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

SLOT_OFFSET = 510_224_926


# -- addressing ---------------------------------------------------------


def test_base58_matches_the_known_usdt_contract() -> None:
    assert tron_address_to_hex20(USDT_CONTRACT) == "0x" + "a614f803b6fd780986a42c78ec9c7f77e6ded13c"
    assert hex20_to_tron_address("0x" + "a614f803b6fd780986a42c78ec9c7f77e6ded13c") == USDT_CONTRACT


def test_burn_address_is_the_zero_account() -> None:
    assert hex20_to_tron_address("0x" + "00" * 20) == TRON_BURN
    assert TRON_BURN in TRON_CODEC.burn_addresses


def test_bad_checksum_is_rejected() -> None:
    broken = VICTIM[:-1] + ("a" if VICTIM[-1] != "a" else "b")
    assert not is_tron_address(broken)
    with pytest.raises(ValueError):
        tron_address_to_hex20(broken)


def test_topic_round_trip_is_base58() -> None:
    topic = TRON_CODEC.to_topic(VICTIM)
    assert len(topic) == 66 and topic.startswith("0x")
    assert TRON_CODEC.from_topic(topic) == VICTIM
    assert TRON_CODEC.fungible_standard == "TRC20"
    assert TRON_CODEC.fungible_event_type == "trc20_transfer"


def test_hex_address_normalises_to_base58() -> None:
    assert TRON_CODEC.normalize("0x" + "da" * 20).startswith("T")
    with pytest.raises(DecodeError):
        TRON_CODEC.normalize("not-an-address")


# -- request validation -------------------------------------------------


def test_tron_chain_is_registered() -> None:
    config = get_chain_config("tron")
    assert config.family == "tron" and config.native_symbol == "TRX"
    assert {"key": "tron", "family": "tron"} .items() <= next(
        chain for chain in describe_chains() if chain["key"] == "tron"
    ).items()


def test_tron_target_accepted_on_tron_only() -> None:
    request = AnalyzeRequest(target=VICTIM, from_block=1, chain="tron")
    assert request.chain == "tron" and request.target_type == "address"
    tx = AnalyzeRequest(target="ab" * 32, from_block=1, chain="tron")
    assert tx.target_type == "transaction"
    with pytest.raises(ValueError):
        AnalyzeRequest(target=VICTIM, from_block=1, chain="ethereum")
    with pytest.raises(ValueError):
        AnalyzeRequest(target="0x" + "ab" * 20, from_block=1, chain="tron")


# -- decoding -----------------------------------------------------------


def make_log(sender: str, recipient: str, value: int, block: int, tx: str = "11" * 32) -> dict:
    return {
        "address": USDT_CONTRACT,
        "topics": [TRANSFER_TOPIC, TRON_CODEC.to_topic(sender), TRON_CODEC.to_topic(recipient)],
        "data": "0x" + format(value, "064x"),
        "transactionHash": "0x" + tx,
        "blockNumber": block,
        "logIndex": 1,
    }


def test_decoder_keeps_base58_addresses() -> None:
    log = make_log(VICTIM, HOP, 150_000_000, 88681854)
    event = TransferDecoder().decode(
        log,
        token_metadata=TokenMetadata(contract_address=USDT_CONTRACT, symbol="USDT", decimals=6),
        block_timestamp=1_796_000_000,
        codec=TRON_CODEC,
    )
    assert event.from_address == VICTIM and event.to_address == HOP
    assert event.contract_address == USDT_CONTRACT
    assert event.asset_standard == "TRC20" and event.event_type == "trc20_transfer"
    assert event.amount == 150.0 and event.token_symbol == "USDT"


def tron_event(sender: str, recipient: str, block: int, log_index: int = 1, amount: float = 150.0) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address=USDT_CONTRACT,
        event_type="trc20_transfer",
        asset_standard="TRC20",
        from_address=sender,
        to_address=recipient,
        value_raw=int(amount * 10**6),
        amount=amount,
        token_symbol="USDT",
        decimals=6,
        block_number=block,
        block_timestamp=1_796_000_000 + block,
        tx_hash="0x" + f"{block:02x}".rjust(64, "0"),
        log_index=log_index,
    )


def test_heuristics_report_the_chain_spelling() -> None:
    events = [tron_event(VICTIM, HOP, 10)]
    finding = AnomalyFinding(
        type="bridge_activity",
        severity="medium",
        description="lowercased by the detector",
        node=VICTIM.lower(),
        path=[HOP.lower(), "0x" + "22" * 32],
    )
    restored = restore_display_addresses([finding], events)[0]
    assert restored.node == VICTIM
    assert restored.path[0] == HOP and restored.path[1] == "0x" + "22" * 32


def test_exit_hop_skips_the_tron_burn_address() -> None:
    events = [
        DecodedTransferEvent(
            contract_address=USDT_CONTRACT,
            event_type="trc20_transfer",
            asset_standard="TRC20",
            from_address=VICTIM,
            to_address=TRON_BURN,
            value_raw=1,
            amount=1.0,
            token_symbol="USDT",
            decimals=6,
            block_number=5,
            block_timestamp=1_796_000_000,
            tx_hash="0x" + "33" * 32,
            log_index=1,
        ),
        DecodedTransferEvent(
            contract_address=USDT_CONTRACT,
            event_type="trc20_transfer",
            asset_standard="TRC20",
            from_address=VICTIM,
            to_address=HOP,
            value_raw=150_000_000,
            amount=150.0,
            token_symbol="USDT",
            decimals=6,
            block_number=6,
            block_timestamp=1_796_000_012,
            tx_hash="0x" + "44" * 32,
            log_index=2,
        ),
    ]
    hop = resolve_exit_hop(
        events, target=VICTIM, burn_addresses=TRON_CODEC.burn_addresses
    )
    assert hop is not None and hop.address == HOP


# -- the client ---------------------------------------------------------


class StubResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def json(self) -> dict:
        return self._payload


class StubSession:
    """Serves the three TRON endpoints the client uses, from fixed data."""

    def __init__(self, head_number: int, transfers: list[dict], block_times: dict[int, int]) -> None:
        self.head_number = head_number
        self.transfers = transfers
        self.block_times = block_times
        self.calls: list[str] = []

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
        self.calls.append(url)
        if url.endswith("/wallet/getnowblock"):
            return StubResponse({"block_header": {"raw_data": {"number": self.head_number, "timestamp": (self.head_number + SLOT_OFFSET) * 3000}}})
        if url.endswith("/wallet/getblockbynum"):
            number = int((json or {}).get("num", 0))
            return StubResponse({"block_header": {"raw_data": {"number": number, "timestamp": self.block_times.get(number, (number + SLOT_OFFSET) * 3000)}}})
        if "/transactions/trc20" in url:
            return StubResponse({"data": self.transfers, "meta": {"page_size": len(self.transfers)}})
        raise AssertionError(f"unexpected url {url}")


def transfer(sender: str, recipient: str, value: int, block: int, tx: str = "55" * 32) -> dict:
    return {
        "block_timestamp": (block + SLOT_OFFSET) * 3000,
        "from": sender,
        "to": recipient,
        "type": "Transfer",
        "value": str(value),
        "transaction_id": tx,
        "token_info": {"address": USDT_CONTRACT, "decimals": 6, "name": "Tether USD", "symbol": "USDT"},
    }


def build_client(transfers: list[dict], head: int = 2000) -> TronClient:
    session = StubSession(head, transfers, {})
    return TronClient(Settings(), api_url="https://tron.example", session=session)


def test_block_number_comes_from_the_slot_grid() -> None:
    client = build_client([])
    assert client.block_from_timestamp((1234 + SLOT_OFFSET) * 3000) == 1234


def test_transfers_become_log_shaped_and_dedupe() -> None:
    rows = [
        transfer(VICTIM, HOP, 150_000_000, 1990, tx="aa" * 32),
        {"block_timestamp": 1, "from": VICTIM, "to": HOP, "type": "Approval", "value": "5", "transaction_id": "bb" * 32, "token_info": {"address": USDT_CONTRACT, "decimals": 6, "symbol": "USDT"}},
    ]
    client = build_client(rows)
    logs = client.get_transfer_logs_for_participant(VICTIM, 1980, 2000)
    assert len(logs) == 1, "Approval rows are not transfers"
    log = logs[0]
    assert log["address"] == USDT_CONTRACT
    assert TRON_CODEC.from_topic(log["topics"][1]) == VICTIM
    assert TRON_CODEC.from_topic(log["topics"][2]) == HOP
    assert int(log["data"], 16) == 150_000_000
    assert log["blockNumber"] == 1990
    metadata = client.get_token_metadata(USDT_CONTRACT)
    assert (metadata.symbol, metadata.decimals) == ("USDT", 6)
    # the same transfer from the other side's query de-duplicates on (tx, index)
    assert log["logIndex"] == stable_log_index("aa" * 32, VICTIM, HOP, 150_000_000)


def test_rows_outside_the_block_window_are_dropped() -> None:
    client = build_client([transfer(VICTIM, HOP, 10, 1990, tx="cc" * 32)])
    assert client.get_transfer_logs_for_participant(VICTIM, 1991, 2000) == []


def test_tron_cap_differs_from_the_evm_cap() -> None:
    settings = Settings(max_block_range=5, tron_max_block_range=50_000)
    client = TronClient(settings, api_url="https://tron.example", session=StubSession(10, [], {}))
    assert client.max_block_range == 50_000
    assert client.max_trace_addresses == settings.tron_max_trace_addresses


class ContractStubSession(StubSession):
    """The same stub, plus /wallet/getcontract for the addresses given."""

    def __init__(self, head_number: int, transfers: list[dict], contracts: set[str]) -> None:
        super().__init__(head_number, transfers, {})
        self.contracts = contracts

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
        if url.endswith("/wallet/getcontract"):
            value = str((json or {}).get("value", ""))
            if value in self.contracts:
                return StubResponse({"contract_address": value, "bytecode": "6080"})
            return StubResponse({})
        return super().request(method, url, params=params, json=json, headers=headers, timeout=timeout)


def build_contract_client(contracts: set[str]) -> TronClient:
    return TronClient(Settings(), api_url="https://tron.example", session=ContractStubSession(2000, [], contracts))


def test_a_token_contract_is_refused_as_a_tron_root() -> None:
    """The USDT contract as a root once produced a report describing USDT as a
    suspicious wallet with 3,585 nodes below it. It is a request error."""

    import pytest

    from app.core.exceptions import UnsupportedTargetError
    from app.services.pipeline import refuse_contract_root

    client = build_contract_client({USDT_CONTRACT})
    assert client.is_contract(USDT_CONTRACT) is True
    assert client.is_contract(VICTIM) is False

    with pytest.raises(UnsupportedTargetError) as raised:
        refuse_contract_root("tron", client, USDT_CONTRACT)
    assert "token contract, not a wallet" in raised.value.message
    assert raised.value.status_code == 422

    # A wallet root is untouched.
    refuse_contract_root("tron", client, VICTIM)


def test_the_evm_path_is_not_gated_by_the_tron_rule() -> None:
    """A token contract as an EVM root is a real question, and it still runs."""

    from app.services.pipeline import refuse_contract_root

    class RefusingClient:
        def is_contract(self, address: str) -> bool:  # pragma: no cover - must not be called
            raise AssertionError("the EVM path must not consult the TRON contract check")

    refuse_contract_root("ethereum", RefusingClient(), "0xdAC17F958D2ee523a2206206994597C13D831ec7")


# -- block numbers are read, not derived ---------------------------------


def _client(monkeypatch, *, answers: dict[str, int] | None = None, refuse: bool = False) -> TronClient:
    """A client whose chain calls are stubs, keyed by transaction hash."""

    client = TronClient(Settings(), api_url="https://stub.invalid")
    answers = answers or {}

    def fake_request(method, path, params=None, body=None, attempts=3):
        if path == "/wallet/gettransactioninfobyid":
            if refuse:
                from app.core.exceptions import RpcQueryError

                raise RpcQueryError("stub refuses", details={"path": path})
            tx = (body or {}).get("value", "")
            return {"blockNumber": answers.get(tx, 0)}
        if path.startswith("/v1/accounts/"):
            return {"data": []}
        raise AssertionError(f"unexpected path {path}")

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "timestamp_for_block", lambda block: 1_796_000_000_000)
    monkeypatch.setattr(client, "_fetch_trc20", lambda address, lo, hi: [
        {
            "transaction_id": "72c9c9c6aa",
            "block_timestamp": 1_796_000_000_000,
            "from": VICTIM,
            "to": HOP,
            "type": "Transfer",
            "value": "4792829",
            "token_info": {"address": USDT_CONTRACT, "symbol": "USDT", "decimals": 6},
        }
    ])
    return client


def test_a_transfer_block_comes_from_the_transaction_not_the_grid(monkeypatch) -> None:
    """The grid put the exit hop three blocks above the block it is in."""

    client = _client(monkeypatch, answers={"72c9c9c6aa": 88_681_926})
    monkeypatch.setattr(client, "_block_in_window", lambda *a, **k: 88_681_929)
    logs = client._transfers_in_window(VICTIM, 88_681_900, 88_682_000)
    assert logs and logs[0]["blockNumber"] == 88_681_926


def test_a_refused_lookup_says_so_rather_than_pretending(monkeypatch) -> None:
    client = _client(monkeypatch, refuse=True)
    monkeypatch.setattr(client, "_block_in_window", lambda *a, **k: 88_681_929)
    logs = client._transfers_in_window(VICTIM, 88_681_900, 88_682_000)
    assert logs and logs[0]["blockNumber"] == 88_681_929
    warnings = client.take_warnings()
    assert any("derived from the timestamp" in warning for warning in warnings), warnings


def test_one_resolved_block_answers_every_row_in_that_slot(monkeypatch) -> None:
    """A lookup per row is what cost the TRON trace thirty seconds.

    Many transfers share a 3-second block. Once one row in a slot is resolved,
    every other row with that timestamp is answered from it, so the trace pays for
    blocks rather than for rows.
    """

    client = TronClient(Settings(), api_url="https://stub.invalid")
    calls: list[str] = []

    def fake_request(method, path, params=None, body=None, attempts=3):
        if path == "/wallet/gettransactioninfobyid":
            calls.append((body or {}).get("value", ""))
            return {"blockNumber": 88_681_926}
        if path.startswith("/v1/accounts/"):
            return {"data": []}
        raise AssertionError(path)

    rows = [
        {
            "transaction_id": f"tx{index}",
            "block_timestamp": 1_796_000_000_000,
            "from": VICTIM,
            "to": HOP,
            "type": "Transfer",
            "value": "1000000",
            "token_info": {"address": USDT_CONTRACT, "symbol": "USDT", "decimals": 6},
        }
        for index in range(6)
    ]
    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "timestamp_for_block", lambda block: 1_796_000_000_000)
    monkeypatch.setattr(client, "_fetch_trc20", lambda address, lo, hi: rows)

    logs = client._transfers_in_window(VICTIM, 88_681_900, 88_682_000)
    assert len(logs) == 6
    assert {log["blockNumber"] for log in logs} == {88_681_926}
    assert len(calls) == 1, f"one block, one lookup, got {len(calls)}"
