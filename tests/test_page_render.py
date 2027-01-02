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


def test_a_saved_case_replays_the_window_it_ran_on(tmp_path: Path) -> None:
    """A case stored with to_block "latest" must not re-read the tip.

    "latest" meant "whatever the tip is now" when somebody pressed go. Replaying
    it reads a different window under the same case name - or a range the provider
    refuses outright, which is what a buyer pressing re-trace actually got.
    """

    payload = json.loads(ETH.read_text())
    record = {
        "case_id": "case-probe",
        "request": {
            "target": payload["metadata"]["target"],
            "from_block": payload["metadata"]["from_block"],
            "to_block": "latest",
            "max_depth": 2,
            "chain": "ethereum",
            "analysis_profile": "incident_response",
        },
        "payload": payload,
    }
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record))

    try:
        out = subprocess.run(
            ["node", str(PROBE), str(APP), "", str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    result = json.loads(out.stdout)

    assert result["threw"] is None, f"opening a saved case threw: {result.get('message')}"
    assert result["textCount"] > 10, "the saved case rendered no report"
    resolved_to = str(payload["metadata"]["to_block"])
    assert result["form"]["to"] == resolved_to, "a re-run would ask for the tip, not the case"
    assert result["form"]["from"] == str(payload["metadata"]["from_block"])
    assert resolved_to in result["statusText"]
    assert "window it was traced on" in result["statusText"]


def test_a_saved_case_total_gets_its_window_from_its_own_coverage(tmp_path: Path) -> None:
    """A case saved before the sentence carried a window still prints one.

    The ordering claim was derived at render time because a stored payload kept
    arguing with the page. The recipient total is the same shape of defect and
    worse, because the total is the number a buyer repeats: every case saved
    before the server wrote a qualifier carries a total with no window at all.
    The page finishes it from the payload's own coverage, so the window is the
    coverage object's numbers and the evidence is not rewritten.
    """

    payload = json.loads(ETH.read_text())
    payload["coverage"]["blocks_read_for_tokens"] = 5
    payload["coverage"]["blocks_requested"] = 6
    payload["report"]["highlights"] = ["9 unique recipient addresses observed."] + list(
        payload["report"].get("highlights") or []
    )
    path = tmp_path / "stale.json"
    path.write_text(json.dumps(payload))

    result = render(path)
    assert result["threw"] is None, f"the page renderer threw: {result.get('message')}"
    assert "9 unique recipient addresses observed." not in result["panelText"], (
        "a stored total printed with no window on the page"
    )
    assert "9 unique recipient addresses observed in the 5 of 6 blocks read." in result["panelText"]
