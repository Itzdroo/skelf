"""The paragraph a complainant reads: each case writes its own sentence."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.plain_summary import (
    STOPPED_AT_CONTRACT,
    STOPPED_AT_EXCHANGE,
    STOPPED_AT_WALLET,
    NOT_FOLLOWED,
    RECEIVED_AND_HELD,
    build_plain_summary,
    where_it_stopped,
)


def hop(amount=10.0, symbol="USDT", entity=None):
    return SimpleNamespace(amount=amount, token_symbol=symbol, entity=entity)


def trail(hops=()):
    return SimpleNamespace(hops=list(hops))


def step(sender, recipient):
    return SimpleNamespace(from_address=sender, to_address=recipient)


def test_money_that_reached_an_exchange_says_whose_records_hold_it() -> None:
    entity = SimpleNamespace(name="Binance", label="Binance 14")
    text = build_plain_summary(exit_hop=hop(entity=entity), trail=trail(), has_events=True)
    assert "Binance 14" in text
    assert "exchange" in text
    assert "only the exchange can say" in text


def test_a_contract_the_case_called_is_a_step_not_a_destination() -> None:
    exit_hop = hop()
    exit_hop.address = "0xcontract"
    situation = where_it_stopped(
        exit_hop=exit_hop, trail=trail([step("root", "0xcontract")]), has_events=True,
        protocol_addresses=frozenset({"0xcontract"}),
    )
    assert situation == STOPPED_AT_CONTRACT
    text = build_plain_summary(
        exit_hop=exit_hop,
        trail=trail([step("root", "0xcontract")]),
        has_events=True,
        protocol_addresses=frozenset({"0xcontract"}),
    )
    assert "a contract is not a place money sits" in text.lower()


def test_no_exit_hop_says_the_trace_could_not_follow_it_out() -> None:
    text = build_plain_summary(exit_hop=None, trail=trail(), has_events=True)
    assert "could not follow" in text
    assert "not a statement that the trail ends there" in text


def test_a_window_with_no_transfers_does_not_say_nothing_happened() -> None:
    text = build_plain_summary(exit_hop=None, trail=trail(), has_events=False)
    assert "does not mean nothing happened" in text


def test_value_that_left_and_was_not_followed_says_so_rather_than_implying_a_trail() -> None:
    text = build_plain_summary(exit_hop=hop(), trail=trail(), has_events=True)
    assert "could not follow it past" in text


def test_a_wallet_to_wallet_trail_counts_the_wallets_it_passed_through() -> None:
    text = build_plain_summary(
        exit_hop=hop(symbol="USDT"),
        trail=trail([step("root", "a"), step("a", "b")]),
        has_events=True,
        token_symbol="USDT",
    )
    assert "2 wallets" in text
    assert "USDT" in text


def test_there_is_no_fixed_closing_line() -> None:
    """Two different cases must not end with the same sentence."""

    exchange = build_plain_summary(
        exit_hop=hop(entity=SimpleNamespace(name="OKX", label="")), trail=trail(), has_events=True
    )
    wallet = build_plain_summary(
        exit_hop=hop(), trail=trail([step("root", "a")]), has_events=True, token_symbol="USDT"
    )
    assert exchange.split(".")[-2].strip() != wallet.split(".")[-2].strip()


def test_the_paragraph_is_written_after_the_exit_hop_is_found(tmp_path, monkeypatch) -> None:
    """The regression that shipped: the paragraph was built from an ml_risk that
    was still None, so every case took the no-exit-hop branch and told the
    complainant their money was at an exchange while the page showed an ordinary
    wallet. It is written after the assessment now, and this pins the order."""

    from app.core.config import Settings
    from app.models.schemas import AnalyzeRequest, ExitHop, MlRiskAssessment
    from app.services.pipeline import FlowAnalyzer
    from tests.test_native_transfers import WAZIRX_ROOT, StubClient, StubEtherscan, _wazirx_log

    settings = Settings(
        cache_enabled=False,
        ml_history_pages=0,
        persistence_path=tmp_path / "cache.sqlite3",
        analytics_db_path=tmp_path / "analytics.sqlite3",
        native_cache_path=tmp_path / "native.sqlite3",
        max_block_range=5,
    )
    flow = FlowAnalyzer(settings)
    flow._clients["ethereum"] = StubClient({WAZIRX_ROOT: [_wazirx_log()]}, settings, {20331573: 1721283563})
    flow._provider_fingerprints["ethereum"] = "test-provider"
    monkeypatch.setattr(flow, "etherscan_for", lambda chain: StubEtherscan())

    hop = ExitHop(
        address="0x02EfC390c8c60e978e991B15D71EBAA34783f090",
        tx_hash="0x" + "cd" * 32,
        block_number=20331573,
        amount=0.04,
        token_symbol="USDT",
    )
    assessment = MlRiskAssessment(
        model_name="stub",
        model_version="test",
        trained_on="test",
        feature_schema_version="test",
        decision_threshold=0.5,
        exit_hop=hop,
        note="stub assessment",
    )

    class StubRisk:
        def assess(self, *args, **kwargs):
            return assessment

    flow.ml_risk = StubRisk()
    payload = flow.analyze(
        AnalyzeRequest(target=WAZIRX_ROOT, from_block=20331571, to_block=20331575, max_depth=1, use_cache=False)
    )

    assert payload.ml_risk is not None and payload.ml_risk.exit_hop is not None
    summary = payload.report.plain_summary
    assert summary is not None
    # The ordinary-wallet sentence, not the infrastructure one.
    assert "landed somewhere this report treats as infrastructure" not in summary
    assert hop.address not in summary or "wallet" in summary.lower()

    # The other branch that the bug made unreachable: a hop a source names is
    # where the money stopped, and the paragraph has to say so with its label.
    named = MlRiskAssessment(
        model_name="stub",
        model_version="test",
        trained_on="test",
        feature_schema_version="test",
        decision_threshold=0.5,
        exit_hop=ExitHop(
            address="0x001866ae5b3de6caa5a51543fd9fb64f524f5478",
            tx_hash="0x" + "ef" * 32,
            block_number=20331573,
            amount=0.04,
            token_symbol="USDT",
        ),
        note="stub assessment",
    )

    class NamedRisk:
        def assess(self, *args, **kwargs):
            return named

    flow.ml_risk = NamedRisk()
    named_payload = flow.analyze(
        AnalyzeRequest(target=WAZIRX_ROOT, from_block=20331571, to_block=20331575, max_depth=1, use_cache=False)
    )
    named_summary = named_payload.report.plain_summary
    assert named_summary is not None
    assert "Binance 9" in named_summary
    assert "only the exchange can say" in named_summary


def test_a_bad_address_is_answered_in_a_sentence_a_buyer_can_act_on() -> None:
    """The first error a first-time buyer hits used to be the validator's:
    "target: String should have at least 34 characters", which names our field
    and says nothing about what to paste."""

    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    with TestClient(app) as http:
        response = http.get(
            "/api/analyze", params={"target": "0xabc", "from_block": 100, "to_block": 110}
        )
    assert response.status_code == 422
    message = response.json()["detail"]["message"]
    assert "does not look like an address or a transaction hash" in message
    assert "42 characters" in message and "66" in message
    assert "target" not in message.lower()


def test_a_non_fungible_exit_hop_is_not_reported_as_an_amount() -> None:
    """The paragraph told a complainant "Money left the wallet - 1.00 BSIDE"
    while the exit hop beside it said the token is not a sum of money. A number
    like that ends up in a filing."""

    nft = SimpleNamespace(amount=1.0, token_symbol="BSIDE", entity=None, asset_standard="ERC721")
    text = build_plain_summary(exit_hop=nft, trail=trail(), has_events=True)
    assert "1.00 BSIDE" not in text
    assert "non-fungible" in text
    assert "not a sum of money" in text

    # A fungible hop keeps the money sentence it always had.
    fungible = SimpleNamespace(amount=1.0, token_symbol="USDT", entity=None, asset_standard="ERC20")
    money = build_plain_summary(exit_hop=fungible, trail=trail(), has_events=True)
    assert "Money left the wallet" in money


def test_a_fan_out_counts_the_wallets_the_money_reached() -> None:
    """One hop, ten recipients, one sender. Counting senders printed "passed
    through 1 wallet" and then pointed at a single wallet that is not in the
    list - on a case whose actual finding is a root paying ten wallets."""

    hops = [step("root", f"recipient{index}") for index in range(10)]
    text = build_plain_summary(
        exit_hop=hop(symbol="USDT"),
        trail=trail(hops),
        has_events=True,
        token_symbol="USDT",
    )
    assert "reached 10 wallets" in text
    assert "1 wallet" not in text
    assert "each of those wallets" in text


def test_a_single_chain_counts_the_wallets_it_reached_too() -> None:
    """The same sentence has to be true on a chain: three steps, three wallets
    reached, and a singular sentence when only one wallet was."""

    chain = build_plain_summary(
        exit_hop=hop(symbol="USDT"),
        trail=trail([step("root", "a"), step("a", "b"), step("b", "c")]),
        has_events=True,
        token_symbol="USDT",
    )
    assert "reached 3 wallets" in chain

    single = build_plain_summary(
        exit_hop=hop(symbol="USDT"),
        trail=trail([step("root", "a")]),
        has_events=True,
        token_symbol="USDT",
    )
    assert "reached 1 wallet before" in single
    assert "that wallet did with it" in single


def test_a_wallet_that_only_received_says_so_rather_than_that_money_left() -> None:
    """The Euler exploiter's wallet: value in, nothing out. The paragraph said
    money left it and every transfer out landed on infrastructure, which the
    trace had not found - it had found the opposite."""

    held = SimpleNamespace(hops=[], root_outflow=0.0)
    situation = where_it_stopped(exit_hop=None, trail=held, has_events=True)
    assert situation == RECEIVED_AND_HELD
    text = build_plain_summary(exit_hop=None, trail=held, has_events=True)
    assert "no value left the traced wallet" in text
    assert "Money left the wallet" not in text
    assert "infrastructure" not in text
    assert "still in the wallet" in text


def test_a_wallet_that_paid_out_with_no_exit_hop_keeps_the_infrastructure_line() -> None:
    paid = SimpleNamespace(hops=[], root_outflow=12.5)
    assert where_it_stopped(exit_hop=None, trail=paid, has_events=True) == NOT_FOLLOWED
    text = build_plain_summary(exit_hop=None, trail=paid, has_events=True)
    assert "every transfer out landed somewhere this report treats as infrastructure" in text


def test_a_trail_without_the_outflow_number_keeps_the_previous_wording() -> None:
    text = build_plain_summary(exit_hop=None, trail=trail(), has_events=True)
    assert "could not follow" in text


def test_a_trail_that_ends_at_a_holding_wallet_is_not_called_unfollowed() -> None:
    """The Swerve case: the walk reached the wallet and the wallet held all of it.
    The paragraph printed "this trace could not follow it past the address it
    reached" over a graph whose last node received 37.75 ETH and sent nothing on,
    which reads as a failure where the destination is the finding."""

    text = build_plain_summary(
        exit_hop=hop(amount=37.750099, symbol="ETH"),
        trail=trail([]),
        has_events=True,
        token_symbol="ETH",
        exit_hop_held=True,
    )
    assert "reached a wallet that has not moved it on" in text
    assert "could not follow it past" not in text


def test_an_exit_hop_that_did_move_on_keeps_the_unfollowed_sentence() -> None:
    """The old sentence still belongs to a trace that stopped at a wallet which
    was itself moving value, so the change cannot swallow that case."""

    text = build_plain_summary(
        exit_hop=hop(amount=1.0, symbol="USDT"),
        trail=trail([]),
        has_events=True,
        token_symbol="USDT",
        exit_hop_held=False,
    )
    assert "could not follow it past" in text


def test_a_contract_below_the_root_is_described_in_its_own_chain_terms() -> None:
    """The TRON sentence was printed on Ethereum cases, where it named the wrong
    chain and said an address was not read while the same report ranked it."""

    from app.services.ingestion import _contract_skip_note

    address = "0xa3e8af2bc54b2369367b567bf5f71ba92b9b62fa"
    evm = _contract_skip_note(address, "evm")
    assert "TRON" not in evm
    assert "ranked on those" in evm
    assert "not walked as a wallet" in evm

    tron = _contract_skip_note(address, "tron")
    assert "TRON trace follows wallets" in tron
