"""The printed report's ranking table is measured, not eyeballed.

At a 700px page the columns measured 14 / 223 / 96 / 41 / 33 / 83 / 209: Band
collapsed to 41px and wrapped "ranked higher" onto two lines, Transfers scored
to 33px, and the contributions column got 209px, which ran four lines of prose
beside every row. The table is laid out with fixed widths per column now, and
the contributions are a line under the row rather than a seventh column, so they
use the page width a sentence deserves.

This measures the rendered document in Chrome, because the defect is geometry:
the same HTML passes any string check while the row is unreadable. Skips when
Chrome is not installed.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "scripts" / "build_sample_case_file.py"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"

PROBE = """
<script>
window.addEventListener('load', function () {
  var table = document.querySelector('table.ranking');
  var out = { table: null, cols: [], why: null, band: null };
  if (!table) { document.title = 'MEASURE ' + JSON.stringify(out); return; }
  out.table = Math.round(table.getBoundingClientRect().width);
  out.cols = [].slice.call(table.querySelectorAll('thead th')).map(function (th) {
    return Math.round(th.getBoundingClientRect().width);
  });
  var lineHeight = function (element) {
    var style = getComputedStyle(element);
    var value = parseFloat(style.lineHeight);
    if (isFinite(value)) return value;
    return parseFloat(style.fontSize) * 1.5;
  };
  var why = table.querySelector('.why');
  if (why) {
    var whyBox = why.getBoundingClientRect();
    out.why = {
      width: Math.round(whyBox.width),
      lines: Math.round(whyBox.height / lineHeight(why)),
    };
  }
  var cells = table.querySelectorAll('tbody tr td');
  var band = cells[3];
  if (band) {
    var bandBox = band.getBoundingClientRect();
    // The cell's own height carries padding, so the text node is measured
    // instead: one rect per line it is laid out on.
    var bandRange = document.createRange();
    bandRange.selectNodeContents(band);
    var tops = {};
    [].slice.call(bandRange.getClientRects()).forEach(function (rect) { tops[Math.round(rect.top)] = 1; });
    out.band = { width: Math.round(bandBox.width), lines: Object.keys(tops).length };
  }
  document.title = 'MEASURE ' + JSON.stringify(out);
});
</script>
</body>"""


def _payload_with_a_ranking(tmp_path: Path) -> Path:
    payload = json.loads(PAYLOAD.read_text())
    payload.setdefault("ml_risk", {})["ranking"] = [
        {
            "rank": index,
            "address": "0x" + ("A1b2C3d4E5f6" * 3) + "aBcDeF12",
            "score": 0.99 - index * 0.1,
            "band": "high" if index < 3 else "low",
            "transfers_used": 3923 - index * 800,
            "history_source": "alchemy:eth",
            "history_fallback_from": "blockscout:eth",
            "drivers": [
                {"label": "unique counterparty count", "contribution": 20.0 - index},
                {"label": "share of inflow from unqueried wallets", "contribution": -7.15 + index},
            ],
            "contributions": [{"feature": "unique_counterparty_count", "contribution": 20.0 - index}],
            "intercept": -12.5,
        }
        for index in range(1, 5)
    ]
    path = tmp_path / "ranked.json"
    path.write_text(json.dumps(payload))
    return path


@pytest.fixture(scope="module")
def measured(tmp_path_factory: pytest.TempPathFactory) -> dict:
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        pytest.skip("this check needs Chrome")
    workdir = tmp_path_factory.mktemp("print-layout")
    spec = importlib.util.spec_from_file_location("build_sample_case_file_layout", BUILDER)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    html_path = workdir / "report.html"
    builder.render_html(_payload_with_a_ranking(workdir), html_path)
    html_path.write_text(html_path.read_text().replace("</body>", PROBE, 1))
    out = subprocess.run(
        [chrome, "--headless", "--disable-gpu", "--window-size=700,1600", "--dump-dom", html_path.as_uri()],
        check=True,
        capture_output=True,
        text=True,
    )
    marker = out.stdout.find("MEASURE {")
    assert marker >= 0, "the page did not report its own measurements"
    body = out.stdout[marker + len("MEASURE ") :].split("</title>")[0].strip()
    return json.loads(body)


def test_the_band_column_fits_its_longest_word_on_one_line(measured: dict) -> None:
    assert measured["band"] is not None, "the ranking table has no band cell"
    assert measured["band"]["width"] >= 80, f"the band column is {measured['band']['width']}px"
    assert measured["band"]["lines"] == 1, (
        f"the band cell wraps onto {measured['band']['lines']} lines at {measured['band']['width']}px"
    )


def test_the_contributions_run_the_page_width_not_a_narrow_column(measured: dict) -> None:
    assert measured["why"] is not None, "no line says what moved the score"
    assert measured["why"]["width"] >= 0.8 * measured["table"], (
        f"the contributions get {measured['why']['width']}px of a {measured['table']}px table"
    )
    assert measured["why"]["lines"] <= 2, f"the contributions run {measured['why']['lines']} lines"


def test_no_column_collapses(measured: dict) -> None:
    assert len(measured["cols"]) == 6, f"expected six columns, measured {measured['cols']}"
    narrow = [width for width in measured["cols"] if width < 26]
    assert not narrow, f"a column collapsed to {narrow}px: {measured['cols']}"
