from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.ingestion import IngestionEngine
from app.services.walk_jobs import WalkJobStore
from tests.test_coverage import FakeClient, log, topic  # noqa: F401  (shared fixtures)

ROOT = "0x" + "1" * 40
A = "0x" + "2" * 40


class BatchClient(FakeClient):
    """A client whose answer depends on which blocks were asked for."""

    def __init__(self, per_window: dict[tuple[int, int], list[dict]], **kwargs) -> None:
        super().__init__({}, **kwargs)
        self.per_window = per_window
        self.asked: list[tuple[int, int]] = []

    def get_transfer_logs_for_contract(self, contract_address, from_block, to_block):
        self.asked.append((from_block, to_block))
        return list(self.per_window.get((from_block, to_block), []))

    def get_transfer_logs_for_participant(self, address, from_block, to_block):
        return []


def run(client, store, job, batch_blocks=10, clock=None):
    return IngestionEngine()._trace_batched(
        client=client,
        chain="ethereum",
        root_address=ROOT,
        from_block=job.from_block,
        to_block=job.to_block,
        max_depth=1,
        max_logs=10_000,
        clock=clock,
        job=job,
        job_store=store,
        batch_blocks=batch_blocks,
    )


def test_a_transfer_seen_in_two_batches_is_counted_once(tmp_path) -> None:
    # The same transaction and log index in two batches: one transfer. Keyed on
    # address and amount instead, this would be two, and the flow would inflate.
    same = log(ROOT, A, 100, 5, index=3)
    other = log(ROOT, A, 100, 15, index=3)
    client = BatchClient({(1, 10): [same], (11, 20): [same, other]})
    store = WalkJobStore(tmp_path / "jobs.sqlite3")
    job = store.load_or_create(chain="ethereum", target=ROOT, from_block=1, to_block=20, depth=1)

    result = run(client, store, job)

    assert len(result.raw_logs) == 2, "the repeated transfer must not be counted twice"
    assert result.batches_read == 2
    assert job.next_block == 21 and job.status == "complete"


def test_the_next_run_starts_at_the_stored_cursor(tmp_path) -> None:
    client = BatchClient({(1, 10): [log(ROOT, A, 5, 2)], (11, 20): [log(ROOT, A, 6, 12)]})
    store = WalkJobStore(tmp_path / "jobs.sqlite3")
    job = store.load_or_create(chain="ethereum", target=ROOT, from_block=1, to_block=20, depth=1)
    store.advance(job, 11)

    resumed = store.load_or_create(chain="ethereum", target=ROOT, from_block=1, to_block=20, depth=1)
    assert resumed.next_block == 11
    result = run(client, store, resumed)

    assert client.asked == [(11, 20)], "the walk continues where the last one stopped"
    assert any("continued a batched walk at block 11" in w for w in result.warnings)


def test_a_run_that_spends_its_budget_leaves_the_cursor_behind(tmp_path) -> None:
    class Spent:
        @property
        def expired(self) -> bool:
            return True

        stopped_reason = ""
        stopped_note = ""
        seconds = 30

    client = BatchClient({(1, 10): [log(ROOT, A, 5, 2)]})
    store = WalkJobStore(tmp_path / "jobs.sqlite3")
    job = store.load_or_create(chain="ethereum", target=ROOT, from_block=1, to_block=30, depth=1)

    result = run(client, store, job, clock=Spent())

    assert result.batches_read == 0
    stored = store.load_or_create(chain="ethereum", target=ROOT, from_block=1, to_block=30, depth=1)
    assert stored.next_block == 1, "nothing was read, so nothing was consumed"


C = "0x" + "3" * 40
D = "0x" + "4" * 40


class DepthClient(BatchClient):
    """A chain with two hops below the root, one of them only in the late blocks."""

    def __init__(self) -> None:
        early = log(ROOT, A, 100, 5, index=1)
        late = log(ROOT, A, 100, 15, index=1)
        second = log(A, C, 60, 6, index=2)
        third = log(C, D, 10, 7, index=3)
        super().__init__({(1, 10): [early], (11, 20): [late]})
        self.edges = {A.lower(): [second], C.lower(): [third], D.lower(): []}

    def get_transfer_logs_for_participant(self, address, from_block, to_block):
        self.queried.append((address.lower(), from_block, to_block))
        return list(self.edges.get(address.lower(), []))


def run_depth(client, store, job, batch_blocks=10):
    return IngestionEngine()._trace_batched(
        client=client, chain="ethereum", root_address=ROOT,
        from_block=job.from_block, to_block=job.to_block, max_depth=2,
        max_logs=10_000, clock=None, job=job, job_store=store, batch_blocks=batch_blocks,
    )


def test_a_wider_window_is_a_superset_and_reaches_the_second_hop(tmp_path) -> None:
    """A longer window used to produce a smaller case than a short one.

    Each batch restarted from the root and phase two expanded one hop, so the
    extra blocks found more root transfers and nothing below them was asked. The
    frontier is now carried level by level, which is what makes a wide window a
    superset rather than a worse version.
    """

    client = DepthClient()
    store = WalkJobStore(tmp_path / "jobs.sqlite3")
    job = store.load_or_create(chain="ethereum", target=ROOT, from_block=1, to_block=20, depth=2)

    result = run_depth(client, store, job)

    addresses = {str(entry.get("topics", [None, None, None])[2]) for entry in result.raw_logs}
    participants = {address.lower() for address in result.queried_addresses}
    # Both root transfers, and both hops below them, are in the case.
    assert len(result.raw_logs) == 4, "the wide window must carry the narrow window's transfers and more"
    assert C.lower() in participants, "the second hop was never asked about the window"
    # D is one hop past the requested depth, so it is discovered and not read.
    assert D.lower() not in participants, "the walk went deeper than the depth it was asked for"
    assert result.depth_reached == 2
