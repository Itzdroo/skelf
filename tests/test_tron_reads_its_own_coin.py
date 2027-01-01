"""TRON reads the chain's own coin.

The client read TRC-20 transfers and nothing else, so on TRON the tool showed the
token legs of a case and never the leg the money actually moved on. Every
documented exchange theft with a TRON leg moved native TRX, which put the
published attacker wallet on the one leg the tool could not see.

These tests pin the read itself: which transaction shapes carry the coin, that a
TRX amount is divided by a million and not by a quintillion, and that a chain
without a native provider answers "no" rather than crashing a trace.
"""

from __future__ import annotations

from app.core.config import Settings
from app.services.native_transfers import ChainNativeProvider, native_row_to_event
from app.services.tron_client import TronClient
from app.services.tron_native import TronNativeProvider

VICTIM_HEX = "4116187eeda5fc1df7d4e626b8a2f8d883c52ed6c0"
VICTIM = "TBz3DH6GUpg4cEGrcKzs8gSTvLQCGaYk5F"
ATTACKER_HEX = "4178d587fbf3af260cd15127832979bc16de82e97c"
ATTACKER = "TLz7tV8B4hAwYZ54ES1HQfRrdi8SFfxbA1"
PAYMENT_TX = "9ac34fbd821e7eb4e9c5775ebb2b934f6b7eef79bd8ccb6145173d7ea2ee7de6"


def _client() -> TronClient:
    return TronClient(Settings(), api_url="https://tron.example", session=object())


def _transfer(item_tx: str = PAYMENT_TX, amount: int = 6908632408861, sender: str = VICTIM_HEX, recipient: str = ATTACKER_HEX) -> dict:
    return {
        "txID": item_tx,
        "blockNumber": 68994291,
        "block_timestamp": 1737634428000,
        "contractRet": "SUCCESS",
        "raw_data": {
            "contract": [
                {
                    "type": "TransferContract",
                    "parameter": {"value": {"owner_address": sender, "to_address": recipient, "amount": amount}},
                }
            ]
        },
    }


def test_a_trx_payment_becomes_a_native_row():
    row = _client()._native_row(_transfer())

    assert row is not None
    assert row["from"] == VICTIM
    assert row["to"] == ATTACKER
    assert row["value_wei"] == 6908632408861
    assert row["block_number"] == 68994291
    assert row["block_timestamp"] == 1737634428  # seconds, not milliseconds
    assert row["tx_hash"] == "0x" + PAYMENT_TX


def test_the_amount_is_six_decimals_not_eighteen():
    # The row carries sun; the event is what every total in the product reads.
    event = native_row_to_event(_client()._native_row(_transfer()), chain="tron")

    assert event is not None
    assert event.asset_standard == "NATIVE"
    assert event.token_symbol == "TRX"
    assert event.decimals == 6
    assert round(event.amount, 6) == 6908632.408861


def test_a_contract_call_that_sends_trx_is_read_too():
    # A TriggerSmartContract with call_value is TRX going into a contract, which
    # is how a lot of the money leaves a hot wallet. Its address is the
    # destination, not a token contract to skip.
    call = {
        "txID": "aa" * 32,
        "blockNumber": 100,
        "block_timestamp": 1_700_000_000_000,
        "contractRet": "SUCCESS",
        "raw_data": {
            "contract": [
                {
                    "type": "TriggerSmartContract",
                    "parameter": {
                        "value": {
                            "owner_address": VICTIM_HEX,
                            "contract_address": ATTACKER_HEX,
                            "call_value": 5_000_000,
                        }
                    },
                }
            ]
        },
    }

    row = _client()._native_row(call)

    assert row is not None
    assert row["to"] == ATTACKER
    assert row["value_wei"] == 5_000_000


def test_what_moved_nothing_is_not_a_transfer():
    client = _client()

    reverted = _transfer()
    reverted["contractRet"] = "REVERT"
    assert client._native_row(reverted) is None

    no_value = _transfer(amount=0)
    assert client._native_row(no_value) is None

    to_itself = _transfer(recipient=VICTIM_HEX)
    assert client._native_row(to_itself) is None

    token_only = _transfer()
    token_only["raw_data"]["contract"][0]["type"] = "TransferAssetContract"  # TRC-10, not the coin
    assert client._native_row(token_only) is None


def test_the_same_transfer_keeps_its_index_across_reads():
    # Two reads of one window, or two participants' queries, must dedupe onto one
    # movement rather than drawing the edge twice.
    first = _client()._native_row(_transfer())
    second = _client()._native_row(_transfer())

    assert first is not None and second is not None
    assert (first["tx_hash"], first["index"]) == (second["tx_hash"], second["index"])


class _FakeTronClient:
    def __init__(self, rows):
        self._rows = rows
        self.warnings: list[str] = []

    def native_transfer_rows(self, address, from_block, to_block):
        return list(self._rows)


def test_the_provider_turns_rows_into_native_events():
    rows = [_client()._native_row(_transfer())]
    provider = TronNativeProvider(lambda: _FakeTronClient(rows))

    assert provider.supports("tron") is True
    assert provider.supports("ethereum") is False
    events, fetch = provider.events_for(VICTIM, "tron", 68994280, 68994720)
    assert len(events) == 1
    assert events[0].asset_standard == "NATIVE"
    assert fetch.status == "complete"
    assert fetch.source == "trongrid"


def test_a_refused_read_is_a_status_not_a_crash():
    class Broken:
        warnings: list[str] = []

        def native_transfer_rows(self, address, from_block, to_block):
            raise RuntimeError("provider refused")

    provider = TronNativeProvider(lambda: Broken())
    events, fetch = provider.events_for(VICTIM, "tron", 1, 2)

    assert events == []
    assert fetch.status == "read_error"


def test_a_chain_with_no_native_reader_says_so():
    router = ChainNativeProvider({"tron": TronNativeProvider(lambda: _FakeTronClient([]))})

    assert router.supports("tron") is True
    assert router.supports("polygon") is False
    events, fetch = router.events_for("0xabc", "polygon", 1, 2)
    assert events == []
    assert fetch.status == "read_error"


def test_an_impossible_amount_is_unknown_not_huge():
    # TronGrid returns 2**256-1 on some transfers touching attacker addresses.
    # Divided by a million it prints as 1.157920892373162e+71, and one such row
    # swallows every total in the case it lands in.
    from app.services.tron_client import is_impossible_amount

    assert is_impossible_amount(2**256 - 1) is True
    assert is_impossible_amount(2**255) is True
    assert is_impossible_amount(7_925_454_140_749) is False  # 7.9M USDT, a real transfer
    assert is_impossible_amount(0) is False


def test_a_row_with_an_impossible_amount_never_becomes_a_transfer():
    client = _client()
    row = {
        "transaction_id": "bb" * 32,
        "type": "Transfer",
        "from": VICTIM,
        "to": ATTACKER,
        "value": str(2**256 - 1),
        "block_timestamp": 1737634428000,
        "token_info": {"address": "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t", "decimals": 6, "symbol": "USDT"},
    }

    assert client._row_to_log(row, 100) is None


def test_a_native_case_names_its_unit():
    # A Phemex trace printed seven million with no unit beside it, because the
    # caption only ever looked for a token contract.
    from app.services.reporting import amount_unit_line

    event = native_row_to_event(_client()._native_row(_transfer()), chain="tron")
    name, line = amount_unit_line([event])

    assert name == "TRX"
    assert "chain's own coin" in line
