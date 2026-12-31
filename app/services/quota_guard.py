"""Remember which provider has spent its allowance, and for how long.

A spent allowance is not a per-request failure: the next visitor's trace hits
the same wall, and each attempt still costs a provider call. The guard records
the provider and a cooldown, and the analyze route refuses with one plain
sentence while it runs. Process-local, like the demo's trace slot: the app runs
as one instance, and the worst case on a restart is one extra provider call
before the provider refuses again.
"""

from __future__ import annotations

import threading
import time

QUOTA_COOLDOWN_SECONDS = 900

_spent: dict[str, float] = {}
_lock = threading.Lock()


def note_spent(provider: str) -> None:
    """Record that this provider's allowance is spent."""

    if not provider:
        provider = "the data provider"
    with _lock:
        _spent[provider] = time.monotonic() + QUOTA_COOLDOWN_SECONDS


def spent_provider() -> str | None:
    """The provider still in cooldown, or None when nothing is spent."""

    now = time.monotonic()
    with _lock:
        for provider, until in list(_spent.items()):
            if until <= now:
                _spent.pop(provider, None)
                continue
            return provider
    return None


def reset() -> None:
    """Clear the cooldown. Tests use this; nothing in the app calls it."""

    with _lock:
        _spent.clear()
