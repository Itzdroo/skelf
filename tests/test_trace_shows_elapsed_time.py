"""A trace can run for a minute and a half, and the page used to sit on one word.

Nothing on screen said whether it had been four seconds or forty, so a working
trace and a hung one looked the same. The pill counts up while the request is in
flight, and the ticker is stopped before the terminal status so a late tick cannot
leave "Tracing, 12s" on a finished trace.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def test_the_pill_counts_up_during_a_trace():
    source = APP_JS.read_text()
    assert "function startElapsed()" in source
    assert "setStatus(`Tracing, ${seconds}s`)" in source
    body = source.split("async function fetchAnalysis(", 1)[1].split("\n}", 1)[0]
    assert "startElapsed();" in body


def test_the_ticker_stops_before_every_terminal_status():
    source = APP_JS.read_text()
    before_success = source.split('cache_status === "hit" ? "Cached" : "Ready"', 1)[0]
    assert "stopElapsed();" in before_success[-400:]
    assert 'stopElapsed();\n      setStatus("Canceled");' in source
    assert 'stopElapsed();\n    setStatus("");' in source
