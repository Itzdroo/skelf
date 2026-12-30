"""A walk that runs out of time stops itself, keeps what it read, and says so.

The budget used to be checked only at stage boundaries and only by raising, so a
trace that ran long died and the reader got nothing at all. Two live cases made
that unacceptable: a five-block window that could not finish, and the same case
taking 16 seconds one minute and 85 the next.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.ingestion import IngestionEngine
from tests.test_native_transfers import (
    GNO,
    TRANSFER_TOPIC,
    StubClient,
    WAZIRX_ROOT,
)

CASE_ROOT = WAZIRX_ROOT
COUNTERPARTIES = [
    "0x1111111111111111111111111111111111111111",
    "0x2222222222222222222222222222222222222222",
    "0x3333333333333333333333333333333333333333",
]


def _log(to_address: str, log_index: int) -> dict:
    return {
        "blockNumber": 20331573,
        "address": GNO,
        "topics": [
            TRANSFER_TOPIC,
            "0x" + "0" * 24 + CASE_ROOT.removeprefix("0x"),
            "0x" + "0" * 24 + to_address.removeprefix("0x"),
        ],
        "data": hex(10**18),
        "transactionHash": "0x" + f"{log_index:064x}",
        "logIndex": log_index,
    }


class ExpiringClock:
    """A budget that is spent after a set number of provider reads."""

    def __init__(self, after: int) -> None:
        self.seconds = 120.0
        self.after = after
        self.calls = 0
        self.stopped_reason = ""
        self.stopped_note = ""

    @property
    def expired(self) -> bool:
        return self.calls >= self.after

    def check(self, stage: str) -> None:
        return None


class CountingClient(StubClient):
    def __init__(self, clock: ExpiringClock, **kwargs) -> None:
        super().__init__(**kwargs)
        self.clock = clock

    def get_transfer_logs_for_participant(self, address: str, from_block: int, to_block: int) -> list[dict]:
        self.clock.calls += 1
        return super().get_transfer_logs_for_participant(address, from_block, to_block)


def test_a_walk_that_runs_out_of_time_keeps_what_it_read_and_names_the_budget() -> None:
    clock = ExpiringClock(after=3)
    logs = {CASE_ROOT: [_log(address, index + 1) for index, address in enumerate(COUNTERPARTIES)]}
    client = CountingClient(clock, logs=logs, settings=Settings(max_block_range=5))
    client.max_trace_addresses = 100

    result = IngestionEngine()._trace_address(
        client=client,
        root_address=CASE_ROOT,
        from_block=20331571,
        to_block=20331575,
        max_depth=2,
        max_logs=5_000,
        clock=clock,
    )

    assert result.stopped_reason == "time"
    assert "120-second budget" in result.stopped_note
    assert "everything above this line was read" in result.stopped_note
    # The note counts addresses actually read, not addresses queued: the root and
    # two counterparties were read before the clock ran out.
    assert "after reading 2 address(es)" in result.stopped_note
    # It stopped after two reads and kept both of them: a partial trace that says
    # so, rather than an empty one.
    assert len(result.queried_addresses) == 3  # the root and the two it read
    assert result.raw_logs
    assert result.depth_reached == 1
    assert result.stopped_note in result.warnings


def test_a_walk_inside_its_budget_reports_no_stop() -> None:
    clock = ExpiringClock(after=100)
    logs = {CASE_ROOT: [_log(address, index + 1) for index, address in enumerate(COUNTERPARTIES)]}
    client = CountingClient(clock, logs=logs, settings=Settings(max_block_range=5))
    client.max_trace_addresses = 100

    result = IngestionEngine()._trace_address(
        client=client,
        root_address=CASE_ROOT,
        from_block=20331571,
        to_block=20331575,
        max_depth=1,
        max_logs=5_000,
        clock=clock,
    )

    assert result.stopped_reason == ""
    assert result.stopped_note == ""
    assert len(result.queried_addresses) == 4


def test_a_parallel_level_also_stops_at_the_clock() -> None:
    """pool.map blocked until every address in the level finished, so a level of
    a thousand wallets ran minutes past its budget with the clock never read."""

    clock = ExpiringClock(after=3)
    logs = {CASE_ROOT: [_log(address, index + 1) for index, address in enumerate(COUNTERPARTIES)]}
    client = CountingClient(clock, logs=logs, settings=Settings(max_block_range=5))
    client.max_trace_addresses = 100
    client.parallel_fetch_workers = 4

    result = IngestionEngine()._trace_address(
        client=client,
        root_address=CASE_ROOT,
        from_block=20331571,
        to_block=20331575,
        max_depth=2,
        max_logs=5_000,
        clock=clock,
    )

    assert result.stopped_reason == "time"
    assert "120-second budget" in result.stopped_note
    assert result.raw_logs



def test_decoding_stops_at_the_clock_too(tmp_path, monkeypatch) -> None:
    """Every log asks for a block timestamp and token metadata, so a case with
    thousands of logs spent longer decoding than walking, with the clock unread.
    """

    from app.core.config import Settings
    from app.models.schemas import AnalyzeRequest
    from app.services.pipeline import AnalysisBudget, FlowAnalyzer
    from tests.test_native_transfers import StubClient, StubEtherscan

    settings = Settings(
        cache_enabled=False,
        ml_history_pages=0,
        persistence_path=tmp_path / "cache.sqlite3",
        analytics_db_path=tmp_path / "analytics.sqlite3",
        native_cache_path=tmp_path / "native.sqlite3",
        max_block_range=5,
    )
    flow = FlowAnalyzer(settings)
    logs = {CASE_ROOT: [_log(address, index + 1) for index, address in enumerate(COUNTERPARTIES)]}
    client = StubClient(logs=logs, settings=settings, timestamps={20331573: 1721283563})
    flow._clients["ethereum"] = client
    flow._provider_fingerprints["ethereum"] = "test-provider"
    monkeypatch.setattr(flow, "etherscan_for", lambda chain: StubEtherscan())

    class ArmsDuringDecode(AnalysisBudget):
        """Not spent until a timestamp is asked for, which only decoding does."""

        def __init__(self) -> None:
            super().__init__(120.0)
            self.armed = False

        @property
        def expired(self) -> bool:
            return self.armed

        def check(self, stage: str) -> None:
            return None

    budget = ArmsDuringDecode()
    original = client.get_block_timestamp

    def arming_timestamp(block_number: int) -> int:
        budget.armed = True
        return original(block_number)

    monkeypatch.setattr(client, "get_block_timestamp", arming_timestamp)

    payload = flow.analyze(
        AnalyzeRequest(target=CASE_ROOT, from_block=20331571, to_block=20331575, max_depth=1, use_cache=False),
        budget,
    )

    assert payload.coverage.stopped_early is True
    assert payload.coverage.stopped_reason == "time"
    assert "while decoding transfers" in (payload.coverage.stopped_note or "")




def test_a_retry_does_not_start_after_the_deadline() -> None:
    """Five attempts across two providers is up to 24 seconds per address. On a
    case with thousands of addresses that is how a trace with a deadline still
    ran past two minutes, so a retry that would start after the deadline is not
    attempted."""

    import time

    from app.services.backoff import retry_with_backoff

    calls = {"n": 0}

    def always_fails() -> None:
        calls["n"] += 1
        raise RuntimeError("rate limited")

    started = time.monotonic()
    with pytest.raises(RuntimeError):
        retry_with_backoff(always_fails, deadline=started + 0.05)
    # One attempt, then the deadline check refused the first backoff sleep.
    assert calls["n"] == 1
    assert time.monotonic() - started < 1.0
