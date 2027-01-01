from __future__ import annotations

from app.models.schemas import AnalyzeRequest
from app.services.cases import CaseStore

from conftest import ADDR


def test_case_round_trip(tmp_path, empty_payload):
    store = CaseStore(tmp_path / "cases.db")
    request = AnalyzeRequest(target=ADDR, from_block=0, to_block=10)

    record = store.create(
        name="First case", request=request, payload=empty_payload, owner_email="analyst@example.com", notes="demo"
    )
    assert record.case_id

    summaries = store.list("analyst@example.com")
    assert len(summaries) == 1
    assert summaries[0].name == "First case"
    assert summaries[0].chain == "ethereum"
    assert summaries[0].target == ADDR

    loaded = store.get(record.case_id, "analyst@example.com")
    assert loaded is not None
    assert loaded.request.model_dump() == request.model_dump()
    assert loaded.payload.model_dump() == empty_payload.model_dump()
    assert loaded.notes == "demo"

    assert store.delete(record.case_id, "analyst@example.com") is True
    assert store.get(record.case_id, "analyst@example.com") is None
    assert store.delete(record.case_id, "analyst@example.com") is False
    assert store.list("analyst@example.com") == []
