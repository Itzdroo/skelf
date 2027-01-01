"""How many provider calls one trace made, and how many were retries.

A trace's cost is provider round trips, and until now the only number anyone had
was the wall clock at the end. This counts them by kind, per trace, so the phase
that is spending the time can be named rather than guessed at. It is a
measurement, not a limiter: nothing here refuses or delays a call.
"""

from __future__ import annotations

import threading

_lock = threading.Lock()
_counts: dict[str, int] = {}
_retries = 0


def reset() -> None:
    global _retries
    with _lock:
        _counts.clear()
        _retries = 0


def count_call(kind: str) -> None:
    with _lock:
        _counts[kind] = _counts.get(kind, 0) + 1


def count_retry() -> None:
    global _retries
    with _lock:
        _retries += 1


def snapshot() -> dict[str, int]:
    """Every kind that was called, plus the retry total, as one flat dict."""

    with _lock:
        return {**_counts, "retries": _retries, "total": sum(_counts.values())}
