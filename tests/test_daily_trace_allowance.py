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


def test_an_exempt_account_is_skipped_and_a_connection_never_is() -> None:
    """The people who measure the deployed app are not blocked by the cap.

    The exemption is an environment list of account emails, not a tier and not a
    switch, because a switch is a person who asked for beta access and the count
    of those has to stay honest. A connection key is never exempt: it is not a
    person, and an anonymous visitor must meet the same limit as everyone else.
    """

    from types import SimpleNamespace

    routes._exempt_accounts.clear()
    routes._account_emails.clear()
    routes._daily_traces.clear()

    exempt_settings = SimpleNamespace(trace_exempt_emails=frozenset({"owner@example.com"}))
    routes._account_emails["account:exempt"] = "owner@example.com"
    assert routes.trace_exempt("account:exempt", "token", exempt_settings) is True
    assert routes.trace_exempt("client:203.0.113.7", "token", exempt_settings) is False
    assert routes.trace_exempt("account:exempt", None, exempt_settings) is False, (
        "an account key with no session must not be exempt"
    )

    nobody = SimpleNamespace(trace_exempt_emails=frozenset())
    assert routes.trace_exempt("account:other", "token", nobody) is False, "an empty list must exempt nobody"

    routes._exempt_accounts.clear()
    routes._account_emails.clear()


def test_an_unset_exemption_list_exempts_nobody() -> None:
    from types import SimpleNamespace

    routes._exempt_accounts.clear()
    routes._account_emails["account:somebody"] = "somebody@example.com"
    assert routes.trace_exempt("account:somebody", "token", SimpleNamespace()) is False
    routes._account_emails.clear()


def test_the_allowance_is_spent_on_a_walked_trace_not_on_a_request() -> None:
    """A cache hit is free: the sentence says traces, and a hit is not one."""

    from pathlib import Path as _Path

    source = (_Path(__file__).resolve().parents[1] / "app" / "api" / "routes.py").read_text()

    assert 'status != "hit"' in source, (
        "the allowance is no longer conditional on the analysis having been walked, so re-reading a "
        "cached case spends one of the three"
    )
    spend = source.index("daily_trace_spend(daily_key)")
    refusal = source.index("daily_trace_exhausted(daily_key)")
    assert spend > refusal, (
        "the trace is recorded before the request is answered, which is where the cache hit problem came from"
    )


def test_the_refusal_says_how_long_is_left_in_the_window() -> None:
    import time as _time

    routes._daily_traces.clear()
    key = "client:198.51.100.9"
    assert routes.daily_trace_retry_after(key) == 60, "an empty window should still send a usable number"

    routes._daily_traces[key] = [_time.monotonic() - 3600]
    remaining = routes.daily_trace_retry_after(key)
    assert 60 < remaining <= routes.DAILY_WINDOW_SECONDS - 3600 + 1, (
        f"a client that obeys Retry-After would come back at the wrong time: {remaining}"
    )
    routes._daily_traces.clear()
