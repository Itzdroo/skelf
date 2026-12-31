"""Three traces a day is published on both surfaces, so it has to be counted.

The page said "three traces a day per account" and nothing counted anything: the
only limiter was six a minute, which one script can spend in under a minute. A
published allowance that is not enforced is worse than no allowance, because the
paid tiers sell "unlimited free-tier traces" and the free tier already had them.

The counter is keyed on the account where there is one and the connection where
there is not, which is what the sentence promises, and the refusal names the
limit and points at the ladder instead of just saying no.
"""

from __future__ import annotations

from pathlib import Path

from app.api import routes

ROUTES = Path(__file__).resolve().parents[1] / "app" / "api" / "routes.py"


def test_three_traces_a_day_and_the_fourth_is_refused() -> None:
    routes._daily_traces.clear()
    key = "client:203.0.113.7"

    assert [routes.daily_trace_limited(key) for _ in range(3)] == [False, False, False]
    assert routes.daily_trace_limited(key) is True, (
        "a fourth trace in the same day was allowed, so the published allowance is still not real"
    )
    routes._daily_traces.clear()


def test_an_account_and_a_connection_are_counted_separately() -> None:
    routes._daily_traces.clear()

    for _ in range(3):
        assert routes.daily_trace_limited("client:203.0.113.7") is False
    assert routes.daily_trace_limited("client:203.0.113.7") is True
    assert routes.daily_trace_limited("account:9f86d081884c7d65") is False, (
        "a signed-in account inherited the connection's spent allowance, which is not what the page promises"
    )
    routes._daily_traces.clear()


def test_the_refusal_names_the_limit_and_the_way_past_it() -> None:
    source = ROUTES.read_text()

    assert "FREE_TRACES_PER_DAY = 3" in source
    assert "The free trace is {FREE_TRACES_PER_DAY} traces a day" in source, (
        "the refusal no longer names the number, so a person cannot tell what they hit"
    )
    assert "https://skelf.vercel.app/pricing" in source, (
        "the refusal does not point at the ladder, so it reads as a wall rather than a limit"
    )
    assert "lifts the daily limit" in source


def test_the_counter_holds_no_session_token() -> None:
    source = ROUTES.read_text()

    assert "hashlib.sha256(cookie.encode())" in source, (
        "the account key is no longer hashed, so the limiter keeps a live session cookie in memory"
    )
