"""A saved case outlives the process that wrote it.

Two cases were saved tonight and gone within minutes of the next deploy, because
the store was SQLite on an ephemeral disk. The store now uses the configured
database when there is one; this test holds the property that was broken - a case
written by one store is still there for the next one - so the next person to
touch the store cannot regress it quietly.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.models.schemas import AnalyzeRequest, CaseOutcome, CaseSummary, SankeyPayload
from app.services.cases import CaseStore

SAMPLE = Path(__file__).resolve().parents[1] / "app" / "data" / "sample_case.json"


def _request() -> AnalyzeRequest:
    return AnalyzeRequest(target="0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea", from_block=16905890, to_block=16905894)


def test_a_case_written_by_one_store_is_there_for_the_next(tmp_path) -> None:
    db = tmp_path / "cases.sqlite3"
    payload = SankeyPayload.model_validate(json.loads(SAMPLE.read_text()))

    first = CaseStore(db)
    created = first.create(
        name="Survives",
        request=_request(),
        payload=payload,
        owner_email="alice@example.com",
        owner_provider="github",
    )

    # A second store on the same database is what a restart looks like.
    second = CaseStore(db)
    listed = second.list("alice@example.com")
    assert [case.name for case in listed] == ["Survives"]
    assert second.get(created.case_id, "alice@example.com") is not None
    # And it still belongs to one account after the restart.
    assert second.list("bob@example.com") == []


def test_a_judgement_survives_the_restart_with_the_case(tmp_path) -> None:
    db = tmp_path / "cases.sqlite3"
    payload = SankeyPayload.model_validate(json.loads(SAMPLE.read_text()))

    created = CaseStore(db).create(
        name="Phemex", request=_request(), payload=payload, owner_email="alice@example.com"
    )
    CaseStore(db).record_outcome(
        created.case_id,
        "alice@example.com",
        CaseOutcome(
            verdict="solved",
            attacker_wallets=["TLz7tV8B4hAwYZ54ES1HQfRrdi8SFfxbA1"],
            cleared_wallets=["0x0000000000000000000000000000000000000001"],
            notes="native TRX leg",
        ),
    )

    stored = CaseStore(db).outcome_for(created.case_id, "alice@example.com")
    assert stored is not None
    assert stored.verdict == "solved"
    assert stored.attacker_wallets == ["TLz7tV8B4hAwYZ54ES1HQfRrdi8SFfxbA1"]
    assert stored.recorded_at is not None


def test_the_store_says_which_backend_it_is_on(tmp_path) -> None:
    # Only the sqlite store is opened here: a postgres URL is a real connection,
    # and the point of this test is which backend a configuration selects.
    assert CaseStore(tmp_path / "cases.sqlite3").backend == "sqlite"
    assert CaseStore._normalize_url("postgres://user@host/db") == "postgresql://user@host/db"
    assert CaseStore._normalize_url("") is None


def test_the_list_says_what_was_concluded(tmp_path) -> None:
    # A judgement that was recorded has to be visible without opening the case,
    # or the person who recorded it cannot tell that it was kept.
    db = tmp_path / "cases.sqlite3"
    payload = SankeyPayload.model_validate(json.loads(SAMPLE.read_text()))
    store = CaseStore(db)
    created = store.create(name="Phemex", request=_request(), payload=payload, owner_email="alice@example.com")

    assert store.list("alice@example.com")[0].verdict is None
    store.record_outcome(
        created.case_id, "alice@example.com", CaseOutcome(verdict="solved", attacker_wallets=["T1"])
    )
    assert store.list("alice@example.com")[0].verdict == "solved"


def test_the_record_and_the_list_agree_about_the_outcome(tmp_path) -> None:
    # The list said solved while the record a reader opens said null, seconds
    # apart on a settled instance.
    db = tmp_path / "cases.sqlite3"
    payload = SankeyPayload.model_validate(json.loads(SAMPLE.read_text()))
    store = CaseStore(db)
    created = store.create(name="Phemex", request=_request(), payload=payload, owner_email="alice@example.com")
    store.record_outcome(
        created.case_id,
        "alice@example.com",
        CaseOutcome(
            verdict="solved",
            attacker_wallets=["TLz7tV8B4hAwYZ54ES1HQfRrdi8SFfxbA1"],
            cleared_wallets=["0xabc"],
            notes="native TRX leg, two payments",
        ),
    )

    listed = store.list("alice@example.com")[0]
    record = store.get(created.case_id, "alice@example.com")
    assert record is not None
    assert listed.verdict == "solved"
    assert record.verdict == listed.verdict
    assert record.outcome is not None
    assert record.outcome.attacker_wallets == ["TLz7tV8B4hAwYZ54ES1HQfRrdi8SFfxbA1"]
    assert record.outcome.cleared_wallets == ["0xabc"]
    assert record.outcome.notes == "native TRX leg, two payments"


def test_the_list_carries_the_outcome_itself_not_a_copy_of_its_verdict(tmp_path) -> None:
    """A verdict with no outcome object behind it is a second, drifting copy.

    The list used to carry `verdict` as its own field, filled from the stored
    outcome at read time, while the record carried the whole outcome. Two fields
    holding one judgement disagreed for an evening. The verdict is now read off
    the outcome the list carries, so a reader of the list sees the wallets the
    investigator named, not only the word, and there is nothing left to drift.
    """

    db = tmp_path / "cases.sqlite3"
    payload = SankeyPayload.model_validate(json.loads(SAMPLE.read_text()))
    store = CaseStore(db)
    created = store.create(name="Phemex", request=_request(), payload=payload, owner_email="alice@example.com")
    store.record_outcome(
        created.case_id,
        "alice@example.com",
        CaseOutcome(verdict="solved", attacker_wallets=["TLz7tV8B4hAwYZ54ES1HQfRrdi8SFfxbA1"], cleared_wallets=[]),
    )

    listed = store.list("alice@example.com")[0]
    assert listed.outcome is not None, "the list dropped the outcome and kept only the word"
    assert listed.outcome.attacker_wallets == ["TLz7tV8B4hAwYZ54ES1HQfRrdi8SFfxbA1"]
    assert listed.verdict == listed.outcome.verdict

    body = json.loads(listed.model_dump_json())
    assert body["outcome"]["verdict"] == "solved"
    assert body["verdict"] == "solved"


def test_a_case_with_no_outcome_reports_no_verdict() -> None:
    """The verdict is derived, so it cannot be set independently of the outcome."""

    summary = CaseSummary(
        case_id="c1",
        name="unnamed",
        chain="ethereum",
        target="0xabc",
        analysis_profile="incident_response",
        created_at=0,
    )
    assert summary.outcome is None
    assert summary.verdict is None
