"""The case file must state the limits of the trace, in the file.

The exporter read payload.coverage.notes, a field the payload has never carried,
so every case file exported from the app printed "No coverage notes recorded for
this case." under the heading that promises to state what the trace does not
prove. The page said seven things; the file said nothing.

This runs the real builder under node against the real payload, with the caveats
the page passes, and reads the PDF back.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"


def _text(path: str) -> str:
    """Read the PDF the way a reader sees it.

    The project's own extractor reads a browser's PDF; this one is written by
    pdf-lib, whose fonts are subset differently, so pdftotext reads it instead.
    """

    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext is not installed")
    return subprocess.run(["pdftotext", path, "-"], capture_output=True, text=True, check=True).stdout


def _build(options_js: str, out: str) -> str:
    script = """
    const fs = require('fs');
    global.PDFLib = require('%s');
    const { build } = require('%s');
    build(JSON.parse(fs.readFileSync('%s', 'utf8')), %s)
      .then((bytes) => { fs.writeFileSync('%s', Buffer.from(bytes)); console.log(bytes.length); })
      .catch((error) => { console.error(error.message); process.exit(1); });
    """ % (STATIC / "vendor" / "pdf-lib.min.js", STATIC / "case-file.js", PAYLOAD, options_js, out)
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    return out


def test_the_file_prints_the_limits_the_page_prints():
    caveats = [
        "This report reads ERC-20 transfers and the chain's own coin.",
        "1 wallet of the 7 wallets this trace saw was never fetched.",
    ]
    path = _build(json.dumps({"caveats": caveats}), "/tmp/case_file_limits.pdf")
    text = _text(path)
    for line in caveats:
        assert line in text, f"the case file does not print the limit: {line}"
    assert "No coverage notes recorded" not in text


def test_an_exporter_that_passes_nothing_says_so_in_a_sentence():
    path = _build("undefined", "/tmp/case_file_no_limits.pdf")
    text = _text(path)
    assert "No limit was recorded for this case" in text
    assert "No coverage notes recorded" not in text


def test_the_page_passes_its_own_lines_to_the_exporter():
    body = (STATIC / "app.js").read_text().split("function exportPdf(", 1)[1].split("\nfunction printReport(", 1)[0]
    assert "provenanceLines(payload)" in body, (
        "exportPdf no longer hands the page's own caveats to the exporter, so the file and the page can disagree"
    )
