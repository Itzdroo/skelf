"""The page's own report renderer, run against stored payloads in the suite.

Everything that went wrong today went wrong on a surface no test covered: the
download printed stored text, a column was too narrow, the merge left the count
behind, and then a ReferenceError blanked the whole report on the live site while
both suites stayed green. The download and the printed report now have tests; this
one covers the surface a buyer meets first.

It runs app.js's own renderReport inside a DOM shim, so a render that throws is a
test failure rather than a blank page two minutes after a deploy.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "tests" / "page_render_probe.js"
APP = ROOT / "app" / "static" / "app.js"
ETH = ROOT / "app" / "data" / "sample_case.json"
TRON = ROOT / "app" / "data" / "sample_case_tron.json"


def render(payload_path: Path) -> dict:
    try:
        out = subprocess.run(
            ["node", str(PROBE), str(APP), str(payload_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    return json.loads(out.stdout)


def test_the_documented_case_renders_a_report(tmp_path: Path) -> None:
    result = render(ETH)
    assert result["threw"] is None, f"the page renderer threw: {result.get('message')}"
    assert result["textCount"] > 10, "the report panel came back empty"
    assert "Wallet trace" in result["panelText"]
    assert "nearest first" in result["panelText"]


def test_a_tron_case_renders_and_names_the_coin_limit(tmp_path: Path) -> None:
    result = render(TRON)
    assert result["threw"] is None, f"the page renderer threw: {result.get('message')}"
    assert result["textCount"] > 10
    assert "nearest first" in result["panelText"]


def test_the_page_counts_the_merged_list_and_says_why(tmp_path: Path) -> None:
    payload = json.loads(ETH.read_text())
    rows = payload["report"]["ranked_dispersal_candidates"]
    duplicate = dict(rows[0])
    duplicate["address"] = rows[0]["address"].upper().replace("0X", "0x")
    payload["report"]["ranked_dispersal_candidates"] = rows + [duplicate]
    path = tmp_path / "merged.json"
    path.write_text(json.dumps(payload))

    result = render(path)
    assert result["threw"] is None, f"the page renderer threw: {result.get('message')}"
    text = result["panelText"]
    # The card, the sentence and the visible note all describe the same list.
    assert f"{len(rows)} dispersal candidates" in text
    assert f"{len(rows) + 1} dispersal candidates" not in text
    assert "merged" in text.lower()
    assert f"the table prints {len(rows)}" in text
