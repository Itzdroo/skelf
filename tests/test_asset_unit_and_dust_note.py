from app.services.reporting import graph_dust_note, amount_unit_line
from app.models.schemas import DecodedTransferEvent

def ev(standard, symbol, contract):
    return DecodedTransferEvent.model_validate({
        "from_address": "0xaaa", "to_address": "0xbbb", "amount": 1.0,
        "token_symbol": symbol, "contract_address": contract,
        "asset_standard": standard, "block_number": 1, "tx_hash": "0xdead",
        "log_index": 0,
        "event_type": "native_transfer" if standard == "NATIVE" else ("trc20_transfer" if standard == "TRC20" else "erc20_transfer"), "value_raw": "1", "decimals": 0,
        "block_timestamp": 0, "depth": 1,
    })

def test_dust_note_names_the_count():
    assert graph_dust_note(3, "TRX") == (
        "This view draws every transfer that was read, including 3 transfers in TRX the trail treated as dust "
        "and did not follow."
    )
    assert graph_dust_note(1, None) == (
        "This view draws every transfer that was read, including 1 transfer the trail treated as dust and did not follow."
    )
    assert graph_dust_note(0, "TRX") is None

def test_multi_asset_case_says_why_no_unit_applies():
    events = [
        ev("NATIVE", "TRX", "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"),
        ev("TRC20", "USDT", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"),
        ev("TRC20", "NFT", "TFczxzPhnThNSqr5by8tvxsdCFRRz6cPNq"),
    ]
    name, line = amount_unit_line(events)
    assert name is None
    assert "more than one asset" in line
    assert "TRX" in line and "USDT" in line and "NFT" in line
    assert "no single unit applies" in line
