from __future__ import annotations

import pytest

from app.services.ingestion import IngestionEngine
from app.services.walk_jobs import WalkJobStore
from tests.test_coverage import FakeClient, log

ROOT = "0x" + "1" * 40
A = "0x" + "2" * 40
B = "0x" + "3" * 40


class AcrossBatches(FakeClient):
    """Root pays A in the first batch; A pays B in the second.

    With each batch restarting from the root, A is discovered and never expanded,
    so the money it moves in the next batch never enters the graph.
    """

    def __init__(self, **kwargs) -> None:
        super().__init__({}, **kwargs)
        self.edges = {
            ROOT: [log(ROOT, A, 100, 10)],
            A: [log(A, B, 90, 60)],
            B: [],
        }
        self.asked: list[str] = []

    def get_transfer_logs_for_contract(self, contract_address, from_block, to_block):
        return [x for x in self.edges.get(contract_address.lower(), []) if from_block <= x["blockNumber"] <= to_block]

    def get_transfer_logs_for_participant(self, address, from_block, to_block):
        self.asked.append(address.lower())
        return [x for x in self.edges.get(address.lower(), []) if from_block <= x["blockNumber"] <= to_block]


def run(client, store, to_block):
    job = store.load_or_create(chain="ethereum", target=ROOT, from_block=1, to_block=to_block, depth=2)
    return IngestionEngine()._trace_batched(
        client=client, chain="ethereum", root_address=ROOT, from_block=1, to_block=to_block,
        max_depth=2, max_logs=10_000, clock=None, job=job, job_store=store, batch_blocks=50,
    )


def test_a_bigger_window_never_produces_less_case(tmp_path) -> None:
    small = run(AcrossBatches(), WalkJobStore(tmp_path / "small.sqlite3"), 50)
    large = run(AcrossBatches(), WalkJobStore(tmp_path / "large.sqlite3"), 100)

    small_addrs = {log["topics"][1] for log in small.raw_logs}
    assert len(large.raw_logs) >= len(small.raw_logs)
    assert len(large.queried_addresses) >= len(small.queried_addresses), (
        "a bigger window read fewer addresses than a smaller one: the frontier was not carried"
    )
    assert len(large.raw_logs) == 2, "the second batch must expand A and find A -> B"
