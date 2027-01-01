"""Following the value through a contract, by amount match only.

A pool is where a complaint starts and the walk refuses it, because the
address-scoped query answers with every user of the pool. This follows only the
transfers that carry on the value that arrived, and says in the warnings which
edges were found that way rather than by wallet.
"""

from __future__ import annotations

from app.services.ingestion import (
    VALUE_FOLLOW_MAX_OUTFLOWS,
    _follow_value_through_contracts,
    erc20_transfer_parts,
    match_value_outflows,
)

POOL = "0x329239599afb305da0a2ec69c58f8a6697f9f88d"
TOKEN = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"


def _log(token: str, amount: int, to: str, index: int = 0, block: int = 26728078) -> dict:
    return {
        "address": token,
        "topics": [
            "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
            "0x" + "0" * 24 + POOL.removeprefix("0x"),
            "0x" + "0" * 24 + to.removeprefix("0x"),
        ],
        "data": hex(amount),
        "logIndex": index,
        "blockNumber": block,
        "transactionHash": "0x" + "ab" * 32,
    }


def test_a_transfer_log_decodes_to_token_amount_and_recipient() -> None:
    parts = erc20_transfer_parts(_log(TOKEN, 1000, "0x" + "11" * 20))
    assert parts["token"] == TOKEN
    assert parts["amount"] == 1000
    assert parts["to"] == "0x" + "11" * 20


def test_only_the_transfer_carrying_the_value_is_matched() -> None:
    """A pool's other users are not the money trail."""

    incoming = {"token": TOKEN, "amount": 69_549_077_695}
    candidates = [
        {"token": TOKEN, "amount": 69_549_077_695, "to": "0xaa"},
        {"token": TOKEN, "amount": 3, "to": "0xbb"},
        {"token": TOKEN, "amount": 500, "to": "0xcc"},
        {"token": "0x" + "99" * 20, "amount": 69_549_077_695, "to": "0xdd"},
    ]
    matched = match_value_outflows(incoming, candidates)
    assert [c["to"] for c in matched] == ["0xaa"]


def test_a_split_inside_the_tolerance_still_counts_and_the_cap_holds() -> None:
    incoming = {"token": TOKEN, "amount": 1000}
    # every one inside the two percent tolerance, so the cap is what limits it
    candidates = [{"token": TOKEN, "amount": 1000 - index * 0.5, "to": f"0x{index:02x}"} for index in range(40)]
    matched = match_value_outflows(incoming, candidates)
    assert len(matched) == VALUE_FOLLOW_MAX_OUTFLOWS
    # nearest to the amount first
    assert matched[0]["amount"] == 1000


class StubContractClient:
    def __init__(self, logs: list[dict]) -> None:
        self.logs = logs
        self.settings = type("S", (), {"value_following_through_contracts": True})()
        self.calls: list[str] = []

    def get_transfer_logs_for_contract(self, address, from_block, to_block):
        self.calls.append(address.lower())
        return [dict(log) for log in self.logs]

    def log_tx_hash(self, log):
        return log["transactionHash"]


def test_the_pass_adds_the_matching_transfer_and_says_it_did() -> None:
    recipient = "0x" + "22" * 20
    client = StubContractClient([_log(TOKEN, 1000, recipient)])
    seen = {}
    incoming_log = _log(TOKEN, 1000, POOL, index=7)
    seen[(incoming_log["transactionHash"], 7)] = incoming_log
    discovered: set[str] = set()
    warnings: list[str] = []

    _follow_value_through_contracts(
        client=client,
        chain="ethereum",
        seen_logs=seen,
        skipped_contracts=[(POOL, 1)],
        from_block=26728078,
        to_block=26728078,
        discovered=discovered,
        warnings=warnings,
    )

    assert client.calls == [POOL]
    assert recipient in discovered
    assert any("by amount match" in w for w in warnings)


def test_a_contract_with_no_matching_outflow_stops_the_trail_and_says_so() -> None:
    client = StubContractClient([_log(TOKEN, 5, "0x" + "33" * 20)])
    incoming_log = _log(TOKEN, 1000, POOL, index=3)
    seen = {(incoming_log["transactionHash"], 3): incoming_log}
    warnings: list[str] = []

    _follow_value_through_contracts(
        client=client,
        chain="ethereum",
        seen_logs=seen,
        skipped_contracts=[(POOL, 1)],
        from_block=26728078,
        to_block=26728078,
        discovered=set(),
        warnings=warnings,
    )

    assert any("no transfer out of it" in w for w in warnings)


def test_a_conversion_hop_follows_the_other_side_of_the_same_transaction() -> None:
    """Swerve: USDC arrives at the pool contract and ETH leaves it, so a
    same-asset match finds nothing. The price is the transaction's own pairing,
    not a feed: the outflow in the transaction that took the value in."""

    from app.services.ingestion import NATIVE_TOKEN, match_conversion_hop

    contract = POOL
    incoming = {"token": TOKEN, "amount": 69_549_077_695}
    parts = [
        # the value arriving, in this transaction
        {"token": TOKEN, "amount": 69_549_077_695, "from": "0x" + "44" * 20, "to": contract, "tx": "0xswap"},
        # and what the contract sent out in it
        {"token": NATIVE_TOKEN, "amount": 37_750_098_754_125_524_000, "from": contract, "to": "0x" + "55" * 20, "tx": "0xswap"},
        # another user of the same pool, different transaction
        {"token": NATIVE_TOKEN, "amount": 5, "from": contract, "to": "0x" + "66" * 20, "tx": "0xother"},
    ]
    matched = match_conversion_hop(incoming, contract, parts)
    assert [part["to"] for part in matched] == ["0x" + "55" * 20]


def test_a_transaction_that_took_a_different_amount_is_not_paired() -> None:
    from app.services.ingestion import NATIVE_TOKEN, match_conversion_hop

    incoming = {"token": TOKEN, "amount": 1000}
    parts = [
        {"token": TOKEN, "amount": 5000, "from": "0x" + "44" * 20, "to": POOL, "tx": "0xbig"},
        {"token": NATIVE_TOKEN, "amount": 10, "from": POOL, "to": "0x" + "55" * 20, "tx": "0xbig"},
    ]
    assert match_conversion_hop(incoming, POOL, parts) == []
