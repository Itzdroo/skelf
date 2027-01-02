"""A stored total with no window is finished at render time, from the payload's coverage.

The sample case files were the last surface still printing "9 unique recipient
addresses observed." on a trace that read part of a window: the payload was
captured by an older build and the renderer printed it back. The page now derives
the qualifier the same way it derives the ordering claim, from the payload's own
coverage object, so a capture cannot outlive the rule that a total carries the
window it was counted over.

A line the server already qualified is left exactly as it is: two surfaces
composing the same sentence must not say it twice.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "scripts" / "build_sample_case_file.py"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"
TRON_PAYLOAD = ROOT / "app" / "data" / "sample_case_tron.json"

UNQUALIFIED = "9 unique recipient addresses observed."


def _builder():
    spec = importlib.util.spec_from_file_location("build_sample_case_file_window", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _render(tmp_path: Path, source: Path, mutate) -> str:
    builder = _builder()
    payload = json.loads(source.read_text())
    mutate(payload)
    stale = tmp_path / "payload.json"
    stale.write_text(json.dumps(payload))
    html = tmp_path / "case.html"
    try:
        builder.render_html(stale, html)
    except FileNotFoundError as error:
        pytest.skip(f"the render harness needs node: {error}")
    return html.read_text()


def test_a_stored_total_with_no_window_is_qualified_from_coverage(tmp_path):
    def add_stale_total(payload):
        payload["coverage"]["blocks_read_for_tokens"] = 5
        payload["coverage"]["blocks_requested"] = 6
        payload["report"]["highlights"] = [UNQUALIFIED] + list(payload["report"].get("highlights") or [])

    html = _render(tmp_path, PAYLOAD, add_stale_total)
    assert UNQUALIFIED not in html, "a total with no window survived the render"
    assert "9 unique recipient addresses observed in the 5 of 6 blocks read." in html


def test_a_whole_window_is_named_once_not_twice(tmp_path):
    def add_stale_total(payload):
        payload["coverage"]["blocks_read_for_tokens"] = 5
        payload["coverage"]["blocks_requested"] = 5
        payload["report"]["highlights"] = [UNQUALIFIED] + list(payload["report"].get("highlights") or [])

    html = _render(tmp_path, PAYLOAD, add_stale_total)
    assert "9 unique recipient addresses observed in the 5 blocks read." in html


def test_a_line_the_server_already_qualified_is_left_alone(tmp_path):
    qualified = "9 unique recipient addresses observed in the 5 of 368 blocks read."

    def keep(payload):
        payload["report"]["highlights"] = [qualified] + list(payload["report"].get("highlights") or [])

    html = _render(tmp_path, TRON_PAYLOAD, keep)
    assert qualified in html
    assert "blocks read in the" not in html
    assert "blocks read." in html
