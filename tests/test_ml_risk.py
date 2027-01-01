from __future__ import annotations

import pytest

from app.models.schemas import DecodedTransferEvent
from app.services.graph_builder import GraphConstructionFactory
from app.services.ml.engine import MODEL_PATH, MlRiskEngine
from app.services.ml.exit_hop import resolve_exit_hop
from app.services.ml.features import FEATURE_NAMES, build_profiles
from app.services.ml.model import RiskModel


VICTIM = "0x1111111111111111111111111111111111111111"
EXCHANGE = "0x2222222222222222222222222222222222222222"
TOKEN = "0x3333333333333333333333333333333333333333"
HOP = "0x4444444444444444444444444444444444444444"
LEAF_A = "0x5555555555555555555555555555555555555555"
LEAF_B = "0x6666666666666666666666666666666666666666"


def event(sender: str, recipient: str, amount: float, block: int, log_index: int = 0, contract: str = TOKEN) -> DecodedTransferEvent:
    return DecodedTransferEvent(
        contract_address=contract,
        event_type="erc20_transfer",
        asset_standard="ERC20",
        from_address=sender,
        to_address=recipient,
        value_raw=int(amount * 10**6),
        amount=amount,
        token_symbol="USDT",
        decimals=6,
        block_number=block,
        block_timestamp=1_700_000_000 + block,
        tx_hash=f"0x{block:064x}",
        log_index=log_index,
    )


def peeling_case() -> list[DecodedTransferEvent]:
    return [
        event(VICTIM, EXCHANGE, 5, 1),
        event(VICTIM, HOP, 100, 2),
        event(HOP, LEAF_A, 95, 3),
        event(HOP, LEAF_B, 90, 3, log_index=1),
    ]


def test_exit_hop_skips_exchange_and_token_contract() -> None:
    events = [
        event(VICTIM, EXCHANGE, 5, 1),
        event(VICTIM, TOKEN, 1, 2),
        event(VICTIM, HOP, 100, 3),
        event(HOP, LEAF_A, 95, 4),
    ]
    hop = resolve_exit_hop(events, target=VICTIM, exchange_addresses=frozenset({EXCHANGE}))
    assert hop is not None
    assert hop.address == HOP
    assert hop.tx_hash == f"0x{3:064x}"
    assert hop.skipped_addresses == [EXCHANGE, TOKEN]


def test_exit_hop_is_none_without_outgoing_transfers() -> None:
    events = [event(LEAF_A, VICTIM, 10, 1)]
    assert resolve_exit_hop(events, target=VICTIM) is None


def test_features_describe_the_hop_wallet() -> None:
    profiles = build_profiles(peeling_case())
    hop = profiles[HOP.lower()]
    assert hop.total_in == pytest.approx(100)
    assert hop.total_out == pytest.approx(185)
    assert hop.features["max_fanout"] == 2
    assert hop.features["one_off_counterparty_ratio"] == 1.0
    assert hop.features["out_in_ratio"] == pytest.approx(1.85)
    assert set(hop.features) == set(FEATURE_NAMES)


def test_features_handle_a_wallet_with_no_outgoing_transfers() -> None:
    profiles = build_profiles([event(VICTIM, HOP, 10, 1)])
    leaf = profiles[HOP.lower()]
    assert leaf.features["out_in_ratio"] == 0.0
    assert leaf.features["max_fanout"] == 0
    assert leaf.features["activity_volume"] > 0


def test_shipped_model_scores_and_explains() -> None:
    model = RiskModel.load(MODEL_PATH)
    probability, drivers = model.score({name: 0.0 for name in FEATURE_NAMES})
    assert 0.0 <= probability <= 1.0
    assert [abs(driver.contribution) for driver in drivers] == sorted(
        (abs(driver.contribution) for driver in drivers), reverse=True
    )
    logit = model.intercept + sum(driver.contribution for driver in drivers)
    assert 1.0 / (1.0 + pow(2.718281828459045, -logit)) == pytest.approx(probability, abs=1e-4)


def test_engine_ranks_wallets_downstream_of_the_exit_hop() -> None:
    events = peeling_case()
    graph = GraphConstructionFactory().build(events, max_depth=1)
    assessment = MlRiskEngine().assess(
        graph,
        events,
        [],
        target=VICTIM,
        exchange_addresses=frozenset({EXCHANGE}),
    )
    assert assessment is not None
    assert assessment.exit_hop is not None
    assert assessment.exit_hop.address == HOP
    ranked = [row.address for row in assessment.ranking]
    # The exit hop is reported once, at the top of the assessment, not ranked again.
    assert HOP.lower() not in ranked
    assert VICTIM not in ranked
    assert EXCHANGE.lower() not in ranked
    assert TOKEN.lower() not in ranked
    # Both leaves only receive inside this window, so neither carries a score.
    # Ranking them would put the same low number on both and read as clearance.
    # Nothing moved on below the exit hop, so the order is the wallets that
    # received value and kept it. Refusing to score them left an empty ranking on
    # cases whose thief is one of them; the note says a row here is a candidate
    # and that equal scores are ordered by a tie-break.
    assert ranked, "the wallets that received value are scored when nothing moved on"
    assert HOP.lower() not in ranked
    assert "received value and kept it" in assessment.note
    assert "candidate rather than as a finding" in assessment.note
    assert {row.address for row in assessment.recipients} == {LEAF_A.lower(), LEAF_B.lower()}
    assert "without a score" in assessment.note


def test_a_single_receipt_is_listed_but_never_scored() -> None:
    events = peeling_case()
    graph = GraphConstructionFactory().build(events, max_depth=1)
    assessment = MlRiskEngine().assess(
        graph, events, [], target=VICTIM, exchange_addresses=frozenset({EXCHANGE})
    )
    assert assessment is not None
    recipients = {row.address: row for row in assessment.recipients}
    assert LEAF_A.lower() in recipients
    leaf = recipients[LEAF_A.lower()]
    assert leaf.received_from.lower() == HOP
    assert leaf.amount == 95
    assert leaf.token_symbol == "USDT"
    assert leaf.block_number == 3
    assert leaf.hops_from_exit_hop == 1


def test_identical_scores_are_declared_in_the_note() -> None:
    # Two wallets with the same shape - one receipt in, one equal-value send out
    # - carry the same feature vector and therefore the same score. The note has
    # to say the order among them is alphabetical rather than a ranking.
    hop_a = "0x7777777777777777777777777777777777777777"
    hop_b = "0x8888888888888888888888888888888888888888"
    events = [
        event(VICTIM, HOP, 200, 1),
        event(HOP, hop_a, 100, 2),
        event(HOP, hop_b, 100, 2, log_index=1),
        event(hop_a, LEAF_A, 100, 3),
        event(hop_b, LEAF_B, 100, 3, log_index=1),
    ]
    graph = GraphConstructionFactory().build(events, max_depth=1)
    assessment = MlRiskEngine().assess(graph, events, [], target=VICTIM, profile="defi_audit")
    assert assessment is not None
    scores = [row.score for row in assessment.ranking]
    assert len(scores) >= 2
    assert len(set(scores)) < len(scores)
    assert "alphabetical" in assessment.note


def test_engine_survives_an_empty_case() -> None:
    assessment = MlRiskEngine().assess(GraphConstructionFactory().build([], max_depth=1), [], [], target=VICTIM)
    assert assessment is not None
    assert assessment.exit_hop is None
    assert assessment.ranking == []
    assert assessment.wallets_scored == 0


def test_root_is_scored_for_an_audit_profile_only() -> None:
    events = peeling_case()
    graph = GraphConstructionFactory().build(events, max_depth=1)
    engine = MlRiskEngine()

    incident = engine.assess(graph, events, [], target=VICTIM, profile="incident_response")
    audit = engine.assess(graph, events, [], target=VICTIM, profile="defi_audit")

    assert VICTIM.lower() not in [row.address for row in incident.ranking]
    assert VICTIM.lower() in [row.address for row in audit.ranking]


def test_the_recipient_list_is_capped_and_the_total_is_kept() -> None:
    # A depth-1 star on a busy chain is thousands of single-receipt wallets. The
    # response carries a readable slice of them and the true count, not the lot.
    from app.services.graph_builder import GraphConstructionFactory
    from app.services.ml.engine import MAX_RECIPIENTS, MlRiskEngine

    target = "0x" + "1" * 40
    events = [event(target, "0x" + f"{i:040x}", 1.0 + i, 5) for i in range(1, MAX_RECIPIENTS + 10)]
    graph = GraphConstructionFactory().build(events, max_depth=1)
    assessment = MlRiskEngine().assess(graph, events, [], target=target, profile="defi_audit")
    assert assessment is not None
    assert len(assessment.recipients) == MAX_RECIPIENTS
    # One of them is the exit hop, reported at the top rather than as a recipient.
    assert assessment.recipients_total == len(events) - 1
    assert "largest of" in assessment.note


def test_a_tie_reports_the_wallets_in_it_not_the_rows_beyond_the_first() -> None:
    from app.services.graph_builder import GraphConstructionFactory
    from app.services.ml.engine import MlRiskEngine

    siblings = ["0x" + c * 40 for c in ("7", "8", "9")]
    leaves = ["0x" + c * 40 for c in ("a", "b", "c")]
    events = [event(VICTIM, HOP, 200, 1)]
    for index, sibling in enumerate(siblings):
        events.append(event(HOP, sibling, 100, 2, log_index=index))
        events.append(event(sibling, leaves[index], 100, 3, log_index=index))
    graph = GraphConstructionFactory().build(events, max_depth=1)
    assessment = MlRiskEngine().assess(graph, events, [], target=VICTIM, profile="defi_audit")
    assert assessment is not None
    scores = [row.score for row in assessment.ranking]
    assert len(scores) == len(set(scores)) + 2, "three siblings must share one score"
    # Three wallets are tied, in one group: not two, which is what counting the
    # rows beyond the first of the group would give.
    assert "3 wallets, in one group, share an identical score" in assessment.note


def test_no_tie_means_no_tie_sentence() -> None:
    from app.services.graph_builder import GraphConstructionFactory
    from app.services.ml.engine import MlRiskEngine

    hop_a, hop_b = "0x" + "7" * 40, "0x" + "8" * 40
    events = [
        event(VICTIM, hop_a, 100, 1),
        event(VICTIM, hop_b, 37, 2),
        event(hop_a, LEAF_A, 100, 3),
        event(hop_b, LEAF_B, 37, 4),
    ]
    graph = GraphConstructionFactory().build(events, max_depth=1)
    assessment = MlRiskEngine().assess(graph, events, [], target=VICTIM, profile="defi_audit")
    assert assessment is not None
    assert "share an identical score" not in assessment.note


def test_tron_is_not_ranked_because_the_model_does_not_transfer() -> None:
    """A score that inverts is worse than no score, so the case carries none.

    Measured on unchanged rows the Ethereum model ranks sanctioned TRON wallets
    below ordinary ones (ROC AUC 0.345, 0.462 inside the activity stratum), so a
    TRON case shows the exit hop, the rules and the graph, and a note saying why
    there is no ranking. The old note called the scores a triage order, which
    read as a ranking and was not one.
    """

    events = peeling_case()
    graph = GraphConstructionFactory().build(events, max_depth=3)
    assessment = MlRiskEngine().assess(graph, events, [], target=VICTIM, chain="tron", profile="defi_audit")
    assert assessment is not None
    assert assessment.ranking == []
    assert assessment.wallets_scored == 0
    assert "No wallet is ranked on TRON" in assessment.note
    assert "does not transfer" in assessment.note
    assert "order the triage" not in assessment.note


def test_ethereum_still_ranks_the_same_case() -> None:
    """The control: withholding the ranking is scoped to the chain it fails on."""

    events = peeling_case()
    graph = GraphConstructionFactory().build(events, max_depth=3)
    assessment = MlRiskEngine().assess(
        graph, events, [], target=VICTIM, chain="ethereum", profile="defi_audit"
    )
    assert assessment is not None
    assert assessment.ranking
    assert "No wallet is ranked" not in assessment.note


def test_every_ranked_row_carries_the_transfer_count_it_was_built_on() -> None:
    """A score is a function of a transfer list, so the list length travels with it."""

    from app.services.graph_builder import GraphConstructionFactory
    from app.services.ml.engine import THIN_EVIDENCE_TRANSFERS, MlRiskEngine
    from app.services.ml.features import build_profiles

    target = "0x" + "1" * 40
    # A hop wallet with a handful of transfers, and a leaf with more than the
    # threshold, so both sides of the disclosure are covered by one case.
    events = [event(target, HOP, 100.0, 2)]
    for index in range(3):
        events.append(event(HOP, LEAF_A, 10.0 + index, 3 + index, log_index=index))
    for index in range(THIN_EVIDENCE_TRANSFERS + 5):
        events.append(event(HOP, LEAF_B, 1.0 + index, 50 + index, log_index=index))
    graph = GraphConstructionFactory().build(events, max_depth=2)
    assessment = MlRiskEngine().assess(graph, events, [], target=target, profile="incident_response")
    assert assessment is not None and assessment.ranking

    profiles = build_profiles(events)
    for row in assessment.ranking:
        address = row.address.lower()
        assert row.transfers_used == profiles[address].event_count
        if row.transfers_used >= THIN_EVIDENCE_TRANSFERS:
            assert row.evidence_note is None
        else:
            assert row.evidence_note is not None
            noun = "transfer" if row.transfers_used == 1 else "transfers"
            assert f"{row.transfers_used} {noun}" in row.evidence_note
            assert "less stable" in row.evidence_note


def test_the_thin_note_is_one_sentence_and_names_no_threshold() -> None:
    from app.services.ml.engine import _thin_evidence_note

    assert _thin_evidence_note(19) == (
        "This score rests on 19 transfers, so it is less stable than one built on a fuller history."
    )
    assert _thin_evidence_note(1) == (
        "This score rests on 1 transfer, so it is less stable than one built on a fuller history."
    )
    assert _thin_evidence_note(20) is None
    assert _thin_evidence_note(400) is None


def test_the_note_does_not_describe_transfers_that_were_never_read() -> None:
    """With nothing fetched, "every transfer landed on an exchange" is a claim
    about transfers that do not exist in the case."""

    from app.services.ml.engine import _note

    class Model:
        caveat = ""
        provisional = True

    empty = _note(None, 0, Model(), 0, transfers_used=0)
    assert "No transfers from this wallet appeared in the blocks read" in empty
    assert "every transfer out of the traced wallet" not in empty

    quiet = _note(None, 0, Model(), 0, transfers_used=12)
    assert "every transfer out of the traced wallet landed on an exchange" in quiet


def test_the_exit_hop_does_not_depend_on_the_order_the_events_arrived_in() -> None:
    """Same block, two outgoing transfers, one of them first by log index and the
    other first by transaction hash. The chain's order is block, transaction,
    log - and the same input has to give the same hop however the read returned
    it, or a report names a different asset each time it is run.
    """

    import random

    from app.services.ml.exit_hop import resolve_exit_hop

    first_by_hash = event(VICTIM, HOP, 1.0, 100, log_index=9)
    first_by_hash.tx_hash = "0x" + "0" * 64
    first_by_log = event(VICTIM, LEAF_A, 2.0, 100, log_index=0)
    first_by_log.tx_hash = "0x" + "f" * 64
    events = [first_by_hash, first_by_log]

    expected = resolve_exit_hop(events, target=VICTIM)
    assert expected is not None
    for _ in range(10):
        shuffled = list(events)
        random.shuffle(shuffled)
        hop = resolve_exit_hop(shuffled, target=VICTIM)
        assert hop is not None
        assert hop.address == expected.address
        assert hop.tx_hash == expected.tx_hash
