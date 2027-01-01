"""The case file has to be a file, and the PDF library must not ride on page load.

Export used to open the browser's print dialog and leave the buyer to find "Save
as PDF" and name the document themselves. The builder now produces the PDF in the
browser from the payload already on the page, which only works if the library is
fetched on the click and the builder is loaded with it.
"""

from __future__ import annotations

import gzip
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_pdf_library_is_not_linked_from_the_page():
    for name in ("index.html", "check.html", "methods.html"):
        html = (STATIC / name).read_text()
        assert "pdf-lib" not in html, f"{name} loads the PDF library on page load"


def test_export_loads_the_builder_on_the_click_and_downloads():
    js = (STATIC / "app.js").read_text()
    body = js.split("function exportPdf(", 1)[1].split("\nfunction printReport(", 1)[0]
    assert "loadCaseFileBuilder()" in body
    assert 'type: "application/pdf"' in body
    assert "link.download" in body
    # The print view stays, as the fallback when the download path fails.
    assert "printReport(payload)" in body


def test_the_export_is_not_gated_by_a_tier():
    """The pricing page lists export on the free tier and on every paid one.

    A gate here made the page a promise the app broke: a free user read that PDF
    and JSON export were included and was told to ask for one.
    """

    js = (STATIC / "app.js").read_text()
    assert "function exportAllowed()" not in js
    body = js.split("function exportPdf(", 1)[1].split("\nfunction printReport(", 1)[0]
    assert "paid tiers" not in body
    assert "free during beta" not in body


def test_the_builder_renders_a_real_pdf():
    """The builder is plain JavaScript, so node can run it against a real payload."""

    import json
    import subprocess

    payload = json.loads((STATIC.parent / "data" / "sample_case.json").read_text())
    script = """
    const fs = require('fs');
    global.PDFLib = require('%s');
    const { build } = require('%s');
    build(JSON.parse(fs.readFileSync('%s', 'utf8')))
      .then((bytes) => { fs.writeFileSync('/tmp/case_file_test.pdf', Buffer.from(bytes)); console.log(bytes.length); })
      .catch((error) => { console.error(error.message); process.exit(1); });
    """ % (
        STATIC / "vendor" / "pdf-lib.min.js",
        STATIC / "case-file.js",
        STATIC.parent / "data" / "sample_case.json",
    )
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    written = Path("/tmp/case_file_test.pdf").read_bytes()
    assert written.startswith(b"%PDF-")
    assert int(result.stdout.strip()) > 2000


def test_the_vendored_library_stays_small():
    """It is fetched on demand, but the number is still worth holding to."""

    library = (STATIC / "vendor" / "pdf-lib.min.js").read_bytes()
    assert len(gzip.compress(library, 9)) < 260_000
