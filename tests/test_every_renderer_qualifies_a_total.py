"""A sentence change is not done until all three renderers do it.

Today the recipient total was qualified on the page, then in the printed report,
then in the download, each one found separately by a human reading a document:
the fourth time a fix landed on one renderer and not the others. The three
renderers are app.js's page (`renderReport`), app.js's printed report
(`buildReportHtml`) and case-file.js's download (`buildCaseFilePdf`), and the
download was the one that printed "7 unique recipient addresses observed." while
the page from the same payload said "... in the 5 blocks read".

The behavioural tests for each renderer live beside their probes
(test_page_render.py, test_claims_carry_their_window.py,
test_case_file_download_is_derived.py). This file closes the class: every call
site of copyForRender must hand it the coverage object, so a new call site cannot
quietly print a stored total with no window.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RENDERERS = {
    "page and printed report": ROOT / "app" / "static" / "app.js",
    "download": ROOT / "app" / "static" / "case-file.js",
}

CALL = re.compile(r"copyForRender\(\s*line\s*,(?P<rest>[^;]*?)\)\s*[,)\n]")


def _call_sites(path: Path) -> list[str]:
    source = path.read_text()
    return [match.group(0) for match in CALL.finditer(source)]


def test_every_call_site_hands_the_renderer_the_coverage_object() -> None:
    missing = []
    for name, path in RENDERERS.items():
        sites = _call_sites(path)
        assert sites, f"no copyForRender call sites found in the {name} renderer"
        for site in sites:
            if "coverage" not in site:
                missing.append(f"{name}: {site.strip()[:120]}")
    assert not missing, "a renderer can print a stored total with no window:\n" + "\n".join(missing)


def test_the_three_renderers_all_define_the_window_rule() -> None:
    for name, path in RENDERERS.items():
        source = path.read_text()
        assert "unique recipient address" in source, f"the {name} renderer has no window rule"
        assert "blocks_read_for_tokens" in source, f"the {name} renderer does not read the coverage numbers"
