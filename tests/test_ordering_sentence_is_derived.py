"""A sentence about an order is derived from the list, not read back from a payload.

A case saved before the ordering changed carries the old claim inside its stored
payload. Rendered, the document then argued with itself: the paragraph said
nearest first while the action above it still said "listed in value order,
largest transfer first". A saved case is the copy a buyer keeps and hands to a
lawyer, so both sentences cannot be allowed to survive in one document.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "scripts" / "build_sample_case_file.py"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"

OLD_ACTION = (
    "5 dispersal candidates are listed in value order, largest transfer first. "
    "Read the risk ranking first: value order and risk order answer different questions."
)
OLD_HIGHLIGHT = (
    'The first asset out left the traced wallet to 0x02EfC390c8c60e978e991B15D71EBAA34783f090 at block 16905894 (1 BSIDE). It is one unit of a non-fungible token, not a sum of money. The value list below is in value order, with hops counted from the traced wallet, so it is not the same list as the risk ranking, which is the one that says which wallet to read first.'
)


def _builder():
    spec = importlib.util.spec_from_file_location("build_sample_case_file", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    """Render one stored payload as-is and one carrying the old sentence."""
    workdir = tmp_path_factory.mktemp("ordering")
    builder = _builder()
    try:
        current = workdir / "current.html"
        builder.render_html(PAYLOAD, current)

        payload = json.loads(PAYLOAD.read_text())
        actions = list(payload["report"]["recommended_actions"])
        actions.insert(0, OLD_ACTION)
        payload["report"]["recommended_actions"] = actions
        payload["report"]["highlights"] = [OLD_HIGHLIGHT] + list(payload["report"].get("highlights") or [])
        stale_payload = workdir / "stale.json"
        stale_payload.write_text(json.dumps(payload))
        stale = workdir / "stale.html"
        builder.render_html(stale_payload, stale)
    except FileNotFoundError as error:
        pytest.skip(f"the render harness needs node: {error}")
    return current.read_text(), stale.read_text()


def test_the_current_payload_prints_the_nearest_first_sentence(rendered) -> None:
    current, _ = rendered
    assert "nearest first" in current
    assert "value order" not in current


def test_an_old_payload_does_not_print_two_orderings(rendered) -> None:
    _, stale = rendered
    assert "nearest first" in stale, "the current sentence must still be printed"
    assert "value order" not in stale, "the stored claim must not be printed beside it"


PROBE = r"""
const fs = require("fs");
const [appPath, line] = process.argv.slice(2);
const src = fs.readFileSync(appPath, "utf8");
function extract(name) {
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error("missing " + name);
  let i = src.indexOf("{", start);
  let depth = 0;
  for (let j = i; j < src.length; j++) {
    const c = src[j];
    if (c === "{") depth++;
    else if (c === "}") { depth--; if (depth === 0) return src.slice(start, j + 1); }
  }
  throw new Error("unbalanced " + name);
}
const m = src.match(/const ORDERING_SENTENCE =\n([\s\S]*?);\n/);
if (!m) throw new Error("ORDERING_SENTENCE not found");
const fn = new Function(
  `const ORDERING_SENTENCE =\n${m[1]};\n` + extract("copyForRender") + "\nreturn copyForRender;"
)();
process.stdout.write(fn(line));
"""


def _probe(line: str) -> str:
    import subprocess
    import tempfile

    script = Path(tempfile.mkdtemp()) / "probe.js"
    script.write_text(PROBE)
    try:
        out = subprocess.run(
            ["node", str(script), str(ROOT / "app" / "static" / "app.js"), line],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    return out.stdout


def test_the_old_sentence_is_replaced_by_the_current_one() -> None:
    out = _probe(OLD_ACTION)
    assert "nearest first" in out
    assert "value order" not in out


def test_a_line_that_is_not_about_ordering_is_left_alone() -> None:
    line = "2 counterparties are worth a manual read before any transfer is signed."
    assert _probe(line) == line
