from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4

from app.models.schemas import AnalyzeRequest, CaseOutcome, CaseRecord, CaseSummary, SankeyPayload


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

    def __init__(self, db_path: Path, database_url: str | None = None) -> None:
        self.db_path = db_path
        # A saved case has to outlive a deploy, and on a hosted instance the
        # SQLite file sits on an ephemeral disk: two cases were saved and gone
        # within minutes of the next build. When a database URL is configured the
        # cases live there instead, in the same database the history cache already
        # uses, so a deploy is a restart rather than a wipe.
        self.database_url = self._normalize_url(database_url)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @staticmethod
    def _normalize_url(url: str | None) -> str | None:
        text = (url or "").strip()
        if not text:
            return None
        return "postgresql://" + text[len("postgres://"):] if text.startswith("postgres://") else text

    @property
    def backend(self) -> str:
        return "postgres" if self.database_url else "sqlite"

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
            self._run(connection, 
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
            rows = self._run(connection, 
                """
                select case_id, name, chain, target, analysis_profile, created_at, notes, outcome_json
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
                verdict=_verdict_of(row[7] if len(row) > 7 else ""),
            )
            for row in rows
        ]

    def get(self, case_id: str, owner_email: str) -> CaseRecord | None:
        with self._connect() as connection:
            row = self._run(connection, 
                """
                select case_id, name, chain, target, analysis_profile, created_at, notes, request_json,
                       payload_json, outcome_json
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
            outcome=_outcome_of(row[9] if len(row) > 9 else ""),
            verdict=_verdict_of(row[9] if len(row) > 9 else ""),
        )

    def record_outcome(self, case_id: str, owner_email: str, outcome: CaseOutcome) -> CaseOutcome | None:
        """Store the investigator's judgement on a case they own."""

        stored = outcome.model_copy(update={"recorded_at": outcome.recorded_at or datetime.now(timezone.utc)})
        with self._connect() as connection:
            cursor = self._run(connection, 
                "update cases set outcome_json = ? where case_id = ? and owner_email = ?",
                (stored.model_dump_json(), case_id, owner_email),
            )
            connection.commit()
        return stored if cursor.rowcount > 0 else None

    def outcome_for(self, case_id: str, owner_email: str) -> CaseOutcome | None:
        with self._connect() as connection:
            row = self._run(connection, 
                "select outcome_json from cases where case_id = ? and owner_email = ?",
                (case_id, owner_email),
            ).fetchone()
        if row is None or not row[0]:
            return None
        return CaseOutcome.model_validate_json(row[0])

    def delete(self, case_id: str, owner_email: str) -> bool:
        with self._connect() as connection:
            cursor = self._run(connection, 
                "delete from cases where case_id = ? and owner_email = ?", (case_id, owner_email)
            )
            connection.commit()
        return cursor.rowcount > 0

    def _initialize(self) -> None:
        with self._connect() as connection:
            self._run(connection, self._ddl())
            self._migrate(connection)
            if not self.database_url:
                connection.commit()

    def _ddl(self) -> str:
        created = "bigint" if self.database_url else "integer"
        return f"""
                create table if not exists cases (
                    case_id text primary key,
                    name text not null,
                    chain text not null,
                    target text not null,
                    analysis_profile text not null,
                    created_at {created} not null,
                    notes text not null default '',
                    request_json text not null,
                    payload_json text not null,
                    owner_email text not null default '',
                    owner_provider text not null default '',
                    outcome_json text not null default ''
                )
                """

    def _migrate(self, connection) -> None:
        """Add the ownership columns to a table written before they existed.

        A database written before ownership existed has rows that belong to
        nobody who can sign in, so they are backfilled to a sentinel no session
        can present. The migration is additive and it strands a few demo rows
        rather than exposing them.
        """

        if self.database_url:
            rows = self._run(connection, 
                "select column_name from information_schema.columns where table_name = 'cases'"
            ).fetchall()
            columns = {row[0] for row in rows}
        else:
            columns = {row[1] for row in self._run(connection, "pragma table_info(cases)")}
        if "owner_email" not in columns:
            self._run(connection, "alter table cases add column owner_email text not null default ''")
        if "owner_provider" not in columns:
            self._run(connection, "alter table cases add column owner_provider text not null default ''")
        if "outcome_json" not in columns:
            self._run(connection, "alter table cases add column outcome_json text not null default ''")
        self._run(connection, self._q("update cases set owner_email = ? where owner_email = ''"), (LEGACY_OWNER,))
        self._run(connection, 
            "create index if not exists cases_owner_created on cases(owner_email, created_at desc)"
        )

    def _q(self, sql: str) -> str:
        """The same SQL for both backends: sqlite binds ? and postgres binds %s."""

        return sql.replace("?", "%s") if self.database_url else sql

    def _run(self, connection, sql: str, params: tuple = ()):
        return connection.execute(self._q(sql), params)

    def _connect(self):
        if self.database_url:
            import psycopg

            return psycopg.connect(self.database_url, autocommit=True)
        connection = sqlite3.connect(self.db_path, timeout=10)
        self._run(connection, "pragma busy_timeout = 10000")
        return connection


def _verdict_of(outcome_json: str | None) -> str | None:
    """The verdict from a stored outcome, or None when nobody has recorded one."""

    text = str(outcome_json or "").strip()
    if not text:
        return None
    try:
        return str(CaseOutcome.model_validate_json(text).verdict)
    except Exception:  # a row written by an older build is simply unlabelled
        return None


def _outcome_of(outcome_json: str | None) -> CaseOutcome | None:
    """The stored judgement, or None when nobody has recorded one."""

    text = str(outcome_json or "").strip()
    if not text:
        return None
    try:
        return CaseOutcome.model_validate_json(text)
    except Exception:  # a row written by an older build is simply unlabelled
        return None
