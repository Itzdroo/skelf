

def test_a_dead_pooled_connection_is_reconnected_once(tmp_path, monkeypatch) -> None:
    """On Render every cache read failed with "SSL connection has been closed
    unexpectedly", because the pooler closes a connection that sits idle. The read
    then fell through to a full trace, so the cache was dead and the logs filled
    with a stack trace per request. One reconnect and one retry turns that back
    into a hit."""

    import psycopg

    from app.services.persistence import AnalysisCache

    cache = AnalysisCache(tmp_path / "cache.sqlite3", ttl_seconds=60)
    cache.database_url = "postgresql://stub"  # the Postgres path, without connecting

    attempts: list[int] = []

    class Cursor:
        def __init__(self) -> None:
            self.rows: list[tuple] = []

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            return None

        def execute(self, statement, params) -> None:
            attempts.append(1)
            if len(attempts) == 1:
                raise psycopg.OperationalError("consuming input failed: SSL connection has been closed")
            self.rows = [(1, '{"ok": true}')]

        def fetchone(self):
            return self.rows[0] if self.rows else None

    class Connection:
        closed = False

        def cursor(self) -> Cursor:
            return Cursor()

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(cache, "_postgres", lambda: Connection())

    row = cache._run("select 1", (), fetch=True)

    assert row == (1, '{"ok": true}')
    assert len(attempts) == 2, "the statement is retried exactly once after a reconnect"


def test_a_bad_statement_is_not_retried(tmp_path, monkeypatch) -> None:
    """A broken statement is not a dead connection, and retrying it hides the bug."""

    from app.services.persistence import AnalysisCache

    cache = AnalysisCache(tmp_path / "cache.sqlite3", ttl_seconds=60)
    cache.database_url = "postgresql://stub"
    attempts: list[int] = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            return None

        def execute(self, statement, params) -> None:
            attempts.append(1)
            raise ValueError("syntax error at or near")

    class Connection:
        closed = False

        def cursor(self):
            return Cursor()

    monkeypatch.setattr(cache, "_postgres", lambda: Connection())

    try:
        cache._run("select nope", ())
    except ValueError:
        pass
    assert len(attempts) == 1
