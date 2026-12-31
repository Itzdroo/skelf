"""A walk that can be stopped and picked up where it left off.

A single pass over a published case's window does not fit one trace: a 361-block
window at depth two is minutes of provider time, and the choice was between
refusing it and reading part of it. Batching is the third option. The window is
read in batches, each batch is a complete walk of its own sub-window, and a
cursor in the store says which block the next batch starts at. A run that spends
its budget leaves a cursor behind, so the next run continues instead of starting
again at the top.

Two rules the merge lives or dies by:

* A transfer is identified by its transaction hash and its log index. Not by
  address and amount: the same wallet can be paid the same amount twice in one
  window, and those are two transfers. Deduping on anything else either counts
  one transfer twice (inflating the flow) or drops a real one.
* A batch that was read is a fact about reads, not about the chain. The payload
  says which blocks each run covered, and a batch nobody read is never reported
  as quiet.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class WalkJob:
    chain: str
    target: str
    from_block: int
    to_block: int
    depth: int
    # The next block a run should start at. Equal to from_block on a new job.
    next_block: int
    status: str = "running"
    updated_at: float = 0.0

    @property
    def done(self) -> bool:
        return self.next_block > self.to_block


class WalkJobStore:
    """The cursor, kept in the same SQLite file as the case store."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS walk_jobs (
                    chain TEXT NOT NULL,
                    target TEXT NOT NULL,
                    from_block INTEGER NOT NULL,
                    to_block INTEGER NOT NULL,
                    depth INTEGER NOT NULL,
                    next_block INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (chain, target, from_block, to_block, depth)
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def load_or_create(
        self, *, chain: str, target: str, from_block: int, to_block: int, depth: int, restart: bool = False
    ) -> WalkJob:
        key = (chain.lower(), target.lower(), int(from_block), int(to_block), int(depth))
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM walk_jobs WHERE chain=? AND target=? AND from_block=? AND to_block=? AND depth=?",
                key,
            ).fetchone()
            if row is not None and not restart:
                job = WalkJob(
                    chain=row["chain"],
                    target=row["target"],
                    from_block=row["from_block"],
                    to_block=row["to_block"],
                    depth=row["depth"],
                    next_block=row["next_block"],
                    status=row["status"],
                    updated_at=row["updated_at"],
                )
                if job.next_block > job.to_block:
                    # A finished job is a record, not a cursor: a new run of the
                    # same case starts at the top again.
                    job.next_block = job.from_block
                    job.status = "running"
                return job
            job = WalkJob(
                chain=chain.lower(),
                target=target.lower(),
                from_block=int(from_block),
                to_block=int(to_block),
                depth=int(depth),
                next_block=int(from_block),
            )
            conn.execute(
                "INSERT OR REPLACE INTO walk_jobs VALUES (?,?,?,?,?,?,?,?)",
                (*key, job.next_block, job.status, time.time()),
            )
            return job

    def advance(self, job: WalkJob, next_block: int, *, status: str = "running") -> WalkJob:
        job.next_block = int(next_block)
        job.status = "complete" if job.next_block > job.to_block else status
        job.updated_at = time.time()
        with self._connect() as conn:
            conn.execute(
                "UPDATE walk_jobs SET next_block=?, status=?, updated_at=? "
                "WHERE chain=? AND target=? AND from_block=? AND to_block=? AND depth=?",
                (
                    job.next_block,
                    job.status,
                    job.updated_at,
                    job.chain,
                    job.target,
                    job.from_block,
                    job.to_block,
                    job.depth,
                ),
            )
        return job
