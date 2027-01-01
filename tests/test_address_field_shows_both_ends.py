"""The address field must show both ends of what was pasted.

A 42-character address is wider than the field, so the tail sits out of sight on
the one field where a wrong value means a wrong case. The documented-case button
sets the value from code, which fires no input event, so a listener alone left the
line empty on the path a first-time buyer actually takes.
"""

from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_page_has_the_line_and_the_field():
    html = (STATIC / "index.html").read_text()
    assert 'id="target-full"' in html
    assert 'class="field-full"' in html


def test_line_is_wired_at_load_and_from_the_documented_case():
    js = (STATIC / "app.js").read_text()
    assert "function syncTargetEnds()" in js
    # Wired outside applyChainHints, so it does not depend on a chain change.
    wiring = js.split("const statusPill = document.querySelector", 1)[0]
    assert 'input.addEventListener("input", syncTargetEnds);' in wiring
    # Both documented-case buttons run through one function, so the line is set
    # on either path a first-time buyer takes.
    documented = js.split("function runDocumentedCaseNamed", 1)[1].split("\n}", 1)[0]
    assert "syncTargetEnds();" in documented
    assert 'runDocumentedCaseNamed("ethereum")' in js
    assert 'runDocumentedCaseNamed("tron")' in js
