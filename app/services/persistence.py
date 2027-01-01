from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from app.models.schemas import AnalyzeRequest, SankeyPayload


SCHEMA_VERSION = "tool-b-cache-v3-report-copy-v1"

# A cached payload is a rendered report, copy included. A deploy that changes a
# sentence in that copy left the old sentence being served for the whole TTL, so
# the build the process is running goes into the key: a new build misses, and the
# boot warm fills it again. Without a build id (local runs, tests) the schema
# version alone keys the cache, as before.
def _build_id() -> str:
    """The commit this image was built from.

    Read from the file written at image build time first. The runtime environment
    is not enough on its own: a Docker ENV set at build time shadows the value
    Render passes at runtime, so /api/health reported the previous build while a
    newer one was serving, and a stale document was shipped behind a green deploy.
    """

    for name in ("BUILD_ID_FILE",):
        path = Path(os.environ.get(name, "/app/BUILD_ID"))
        try:
            if path.is_file():
                text = path.read_text().strip()
                if text:
                    return text
        except OSError:
            continue
    return (
        os.environ.get("RENDER_GIT_COMMIT")
        or os.environ.get("GIT_COMMIT")
        or os.environ.get("SOURCE_VERSION")
        or ""
    ).strip()


BUILD_ID = _build_id()


class AnalysisCache:
    """The analysis cache, in Postgres when the deployment has a database.

    On Render the container disk is ephemeral, so a cache in a SQLite file dies
    with the container: every restart paid the full trace again, and the warm
    case the keep-warm job maintains was gone before the next visitor arrived.
    With DATABASE_URL set the rows live in the database and survive a restart;
    without one this is the same SQLite file as before, which is what tests and a
    local run use.
    """

    def __init__(self, db_path: Path, *, ttl_seconds: int, database_url: str | None = None) -> None:
        self.db_path = db_path
        self.ttl_seconds = ttl_seconds
        self.database_url = self._normalize_url(database_url)
        if self.database_url is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # One connection, kept. Opening one per cache operation put a handshake
        # in front of every visitor: a read measured 2.9s from a machine an ocean
        # away from the database, against 0.02s of actual query.
        self._connection: Any = None
        self._lock = threading.Lock()
        self._initialize()

    @staticmethod
    def _normalize_url(url: str | None) -> str | None:
        if not url:
            return None
        if url.startswith("postgres://"):
            return "postgresql://" + url[len("postgres://"):]
        return url

    @property
    def backend(self) -> str:
        return "postgres" if self.database_url else "sqlite"

    def _run(self, statement: str, params: tuple = (), *, fetch: bool = False):
        """One statement, on whichever backend this cache was given."""

        if self.database_url:
            for attempt in (0, 1):
                try:
                    with self._lock:
                        connection = self._postgres()
                        with connection.cursor() as cursor:
                            cursor.execute(statement.replace("?", "%s"), params)
                            return cursor.fetchone() if fetch else None
                except Exception as exc:  # noqa: BLE001 - only a dead connection is retried
                    # A pooled connection can be closed by the pooler while it sits
                    # idle: on Render every cache read then failed with "SSL
                    # connection has been closed unexpectedly" and fell through to
                    # a full trace. One reconnect and one retry turns that back
                    # into a cache hit.
                    if attempt or not _is_connection_error(exc):
                        raise
                    with self._lock:
                        self._close_locked()
        with self._connect() as connection:
            cursor = connection.execute(statement, params)
            row = cursor.fetchone() if fetch else None
            connection.commit()
            return row

    def get(self, request: AnalyzeRequest, *, provider_fingerprint: str) -> SankeyPayload | None:
        cache_key = self.cache_key(request, provider_fingerprint=provider_fingerprint)
        row = self._run(
            "select created_at, payload_json from analysis_cache where cache_key = ?",
            (cache_key,),
            fetch=True,
        )
        if row is None:
            return None
        created_at, payload_json = row
        if self.ttl_seconds and int(time.time()) - int(created_at) > self.ttl_seconds:
            self.delete(cache_key)
            return None
        payload = SankeyPayload.model_validate_json(payload_json)
        return payload.model_copy(
            update={
                "metadata": payload.metadata.model_copy(update={"cache_status": "hit"}),
            }
        )

    def set(self, request: AnalyzeRequest, payload: SankeyPayload, *, provider_fingerprint: str) -> None:
        cache_key = self.cache_key(request, provider_fingerprint=provider_fingerprint)
        payload_json = payload.model_dump_json()
        request_json = json.dumps(self._request_fingerprint(request), sort_keys=True, separators=(",", ":"))
        now = int(time.time())
        if self.ttl_seconds > 0:
            self._run(
                "delete from analysis_cache where created_at < ?",
                (now - self.ttl_seconds,),
            )
        self._run(
            """
            insert into analysis_cache(cache_key, created_at, request_json, payload_json)
            values (?, ?, ?, ?)
            on conflict(cache_key) do update set
                created_at = excluded.created_at,
                request_json = excluded.request_json,
                payload_json = excluded.payload_json
            """,
            (cache_key, now, request_json, payload_json),
        )

    def _postgres(self):
        import psycopg

        if self._connection is None or self._connection.closed:
            self._connection = psycopg.connect(self.database_url, autocommit=True)
        return self._connection

    def _close_locked(self) -> None:
        if self._connection is not None and not self._connection.closed:
            try:
                self._connection.close()
            except Exception:  # noqa: BLE001 - a dead connection closing is not an error
                pass
        self._connection = None

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def delete(self, cache_key: str) -> None:
        self._run("delete from analysis_cache where cache_key = ?", (cache_key,))

    def cache_key(self, request: AnalyzeRequest, *, provider_fingerprint: str) -> str:
        payload: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "build": BUILD_ID,
            "provider": provider_fingerprint,
            "request": self._request_fingerprint(request),
        }
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _initialize(self) -> None:
        if self.database_url:
            self._run(
                """
                create table if not exists analysis_cache (
                    cache_key text primary key,
                    created_at bigint not null,
                    request_json text not null,
                    payload_json text not null
                )
                """
            )
            self._run("create index if not exists idx_analysis_cache_created_at on analysis_cache(created_at)")
            return
        with self._connect() as connection:
            connection.execute("pragma journal_mode = WAL")
            connection.execute(
                """
                create table if not exists analysis_cache (
                    cache_key text primary key,
                    created_at integer not null,
                    request_json text not null,
                    payload_json text not null
                )
                """
            )
            connection.execute("create index if not exists idx_analysis_cache_created_at on analysis_cache(created_at)")
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.execute("pragma busy_timeout = 10000")
        return connection

    @staticmethod
    def _request_fingerprint(request: AnalyzeRequest) -> dict[str, Any]:
        data = request.model_dump(mode="json")
        data.pop("use_cache", None)
        return data


def _is_connection_error(exc: Exception) -> bool:
    """Whether this is a dead connection rather than a bad statement."""

    name = type(exc).__name__
    module = type(exc).__module__ or ""
    return module.startswith("psycopg") and name in {"OperationalError", "InterfaceError"}


def provider_fingerprint(provider_url: str) -> str:
    return hashlib.sha256(provider_url.encode("utf-8")).hexdigest()[:16]
