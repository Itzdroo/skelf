"""The offer to keep a case has to survive the round trip that keeps it.

A signed-out visitor ran a trace, was told "Sign in and it stays on your account",
clicked it, signed in, and landed on an empty tracer: the trace lived in memory
and the navigation threw it away. The click now stashes the request, and the
return saves the case and opens it.
"""

from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_the_offer_keeps_the_trace_before_the_sign_in_round_trip() -> None:
    app_js = (STATIC / "app.js").read_text()
    assert "stashPendingCase()" in app_js
    assert 'querySelector(".save-case-link")' in app_js
    assert "skelf.pendingCase" in app_js


def test_the_return_saves_the_case_and_opens_it() -> None:
    app_js = (STATIC / "app.js").read_text()
    start = app_js.index("async function resumePendingCase")
    end = app_js.index("async function openCase(")
    body = app_js[start:end]
    assert 'fetch("/api/cases"' in body
    assert "openCase(record.case_id)" in body
    assert "localStorage.removeItem(PENDING_CASE_KEY)" in body


def test_the_request_carried_through_is_a_valid_analyze_request() -> None:
    app_js = (STATIC / "app.js").read_text()
    start = app_js.index("function caseRequestFromParams")
    end = app_js.index("function caseName")
    body = app_js[start:end]
    # Only fields AnalyzeRequest accepts: it forbids extras.
    for field in ("chain", "target", "from_block", "to_block", "max_depth"):
        assert field in body
    assert "analysis_profile" not in body


def test_the_settings_page_lists_the_accounts_cases() -> None:
    html = (STATIC / "settings.html").read_text()
    account = (STATIC / "account.js").read_text()
    assert 'id="case-list"' in html
    assert 'id="cases-empty"' in html
    assert 'id="cases-signed-out"' in html
    assert 'fetch("/api/cases"' in account
    assert "paintCases" in account


def test_a_case_can_be_opened_by_link() -> None:
    app_js = (STATIC / "app.js").read_text()
    assert 'get("case")' in app_js
    assert "openCaseFromUrl()" in app_js
