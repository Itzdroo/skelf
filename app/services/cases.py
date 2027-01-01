from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from app.models.schemas import AnalyzeRequest, CaseRecord, CaseSummary, SankeyPayload


LEGACY_OWNER = "legacy@local"


class CaseStore:
    """Persists completed analyses as named cases so investigations survive restarts.

    Shares the SQLite database file with the analysis cache but uses its own
    table. Every case belongs to the account that saved it: the store takes the
    owner on every call and there is no unscoped read, so a route that forgets to
    pass one fails loudly instead of listing everybody's cases.

    Rows written before ownership existed are backfilled to ``LEGACY_OWNER``, a
    sentinel no session can present, so they are visible to nobody rather than to
    everybody.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def create(
        self,
        *,
        name: str,
        request: AnalyzeRequest,
        payload: SankeyPayload,
        owner_email: str,
        owner_provider: str | None = None,
        notes: str | None = None,
    ) -> CaseRecord:
        case_id = uuid4().hex[:12]
        created_at = int(time.time())
        with self._connect() as connection:
            connection.execute(
                """
                insert into cases(
                    case_id, name, chain, target, analysis_profile, created_at, notes,
                    request_json, payload_json, owner_email, owner_provider
                )
                values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    name,
                    request.chain,
                    request.target,
                    request.analysis_profile,
                    created_at,
                    notes or "",
                    request.model_dump_json(exclude={"target_type"}),
                    payload.model_dump_json(),
                    owner_email,
                    owner_provider or "",
                ),
            )
            connection.commit()
        return CaseRecord(
            case_id=case_id,
            name=name,
            chain=request.chain,
            target=request.target,
            analysis_profile=request.analysis_profile,
            created_at=created_at,
            notes=notes,
            request=request,
            payload=payload,
        )

    def list(self, owner_email: str) -> list[CaseSummary]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                select case_id, name, chain, target, analysis_profile, created_at, notes
                from cases
                where owner_email = ?
                order by created_at desc
                """,
                (owner_email,),
            ).fetchall()
        return [
            CaseSummary(
                case_id=row[0],
                name=row[1],
                chain=row[2],
                target=row[3],
                analysis_profile=row[4],
                created_at=row[5],
                notes=row[6] or None,
            )
            for row in rows
        ]

    def get(self, case_id: str, owner_email: str) -> CaseRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                select case_id, name, chain, target, analysis_profile, created_at, notes, request_json, payload_json
                from cases
                where case_id = ? and owner_email = ?
                """,
                (case_id, owner_email),
            ).fetchone()
        if row is None:
            return None
        return CaseRecord(
            case_id=row[0],
            name=row[1],
            chain=row[2],
            target=row[3],
            analysis_profile=row[4],
            created_at=row[5],
            notes=row[6] or None,
            request=AnalyzeRequest.model_validate_json(row[7]),
            payload=SankeyPayload.model_validate_json(row[8]),
        )

    def delete(self, case_id: str, owner_email: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "delete from cases where case_id = ? and owner_email = ?", (case_id, owner_email)
            )
            connection.commit()
        return cursor.rowcount > 0

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                create table if not exists cases (
                    case_id text primary key,
                    name text not null,
                    chain text not null,
                    target text not null,
                    analysis_profile text not null,
                    created_at integer not null,
                    notes text not null default '',
                    request_json text not null,
                    payload_json text not null,
                    owner_email text not null default '',
                    owner_provider text not null default ''
                )
                """
            )
            # A database written before ownership existed has the table without
            # the columns, and its rows belong to nobody who can sign in. Adding
            # the column and backfilling the sentinel is the whole migration; it
            # is additive and it strands a handful of demo rows rather than
            # exposing them.
            columns = {row[1] for row in connection.execute("pragma table_info(cases)")}
            if "owner_email" not in columns:
                connection.execute("alter table cases add column owner_email text not null default ''")
                connection.execute(
                    "update cases set owner_email = ? where owner_email = ''", (LEGACY_OWNER,)
                )
            if "owner_provider" not in columns:
                connection.execute("alter table cases add column owner_provider text not null default ''")
            connection.execute(
                "create index if not exists cases_owner_created on cases(owner_email, created_at desc)"
            )
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.execute("pragma busy_timeout = 10000")
        return connection
