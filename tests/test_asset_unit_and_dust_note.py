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
        "The trail treated 3 transfers in TRX as dust and did not follow them. They stay in the case's "
        "totals rather than being deleted; the graph draws the transfers that touch the wallets it shows, "
        "so a dust transfer may not be on it."
    )
    assert graph_dust_note(1, None) == (
        "The trail treated 1 transfer as dust and did not follow it. It stays in the case's totals rather "
        "than being deleted; the graph draws the transfers that touch the wallets it shows, so a dust "
        "transfer may not be on it."
    )
    assert graph_dust_note(0, "TRX") is None


def test_dust_note_says_where_the_line_fell():
    # The threshold is the largest amount the rule actually called dust on this
    # case, so the sentence states a number a reader can check rather than "below
    # 10", which was never the rule once it went relative.
    line = graph_dust_note(2, "USDT", 0.060001)
    assert "the largest 0.060001 USDT" in line
    assert graph_dust_note(2, "USDT", 0.5).count("the largest 0.5 USDT") == 1


def test_dust_note_does_not_claim_the_graph_draws_everything():
    """The old sentence said the view drew every transfer that was read.

    It did not: the view draws the transfers that touch the wallets it shows, and
    on the documented TRON case the two transfers the trail called dust were not
    on it. The sentence reconciles two numbers, so it cannot be wrong about
    either of them.
    """

    for line in (graph_dust_note(2, "USDT", 0.060001), graph_dust_note(3, None)):
        assert line is not None
        assert "draws every transfer" not in line
        assert "may not be on it" in line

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
