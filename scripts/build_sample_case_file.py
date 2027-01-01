"""Rebuild the sample case file the landing page serves.

``app/static/skelf-sample-case-file.pdf`` is the document a firm is most likely
to read: the landing page links it and outreach points people straight at it. It
is a real case file for the documented Ethereum case, rendered by the same
function the app's export uses, so it shows the ranking, the model's caveat and
the copy that ships.

That makes it a copy of the build, and it goes stale the moment the build
changes. Regenerate it whenever the report copy, the model artifact or the
caveat changes, and commit the result with that change:

    python scripts/build_sample_case_file.py

The payload is the API response for the documented case, stored in
``app/data/sample_case.json`` so the file is reproducible without going back to
the chain. Needs ``node`` (to run the page's own renderer) and a headless Chrome
or Chromium (to print it). ``tests/test_sample_case_file.py`` reads the served
PDF back and fails if it no longer carries the shipped caveat, so a stale file
cannot be committed quietly.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = ROOT / "app" / "static" / "app.js"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"
OUTPUT = ROOT / "app" / "static" / "skelf-sample-case-file.pdf"

# The page's own renderer, lifted out of the bundle and run under node. Only the
# functions buildReportHtml needs are taken, so the PDF is produced by the same
# code a visitor's browser runs rather than by a second template that can drift.
HARNESS = """
const fs = require("fs");
const [appPath, payloadPath, outPath] = process.argv.slice(2);
const src = fs.readFileSync(appPath, "utf8");
const payload = JSON.parse(fs.readFileSync(payloadPath, "utf8"));

function extract(name) {
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error("missing " + name);
  let i = src.indexOf("{", start);
  let depth = 0;
  for (let j = i; j < src.length; j++) {
    const c = src[j];
    if (c === "{") depth++;
    else if (c === "}") {
      depth--;
      if (depth === 0) return src.slice(start, j + 1);
    }
  }
  throw new Error("unbalanced " + name);
}

const names = [
  "countText", "agreeText", "tokenText", "looksPlaceholderToken", "escapeHtml",
  "titleCase", "formatAmount", "shortAddress", "dedupeFindings", "nativeMark",
  "provenanceLines", "buildReportHtml",
];
const constants = src.match(/const PROVISIONAL_SENTENCE =\\n([\\s\\S]*?);\\n/);
if (!constants) throw new Error("PROVISIONAL_SENTENCE not found");

// The copy module is loaded first and given a global to attach to, because the
// page's own renderer reads window.skelfCopy for the sentences it prints. Without
// it the render threw "window is not defined" and the one command this file
// documents did not run at all - so the sample PDF could only ever get staler.
global.window = global;
new Function("window", fs.readFileSync(appPath.replace(/app\\.js$/, "copy.js"), "utf8"))(global.window);

const body = names.map(extract).join("\\n\\n");
const build = new Function(
  `const PROVISIONAL_SENTENCE =\\n${constants[1]};\\n` + body + "\\nreturn { buildReportHtml };"
)().buildReportHtml;

fs.writeFileSync(outPath, build(payload));
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is required to run the page's renderer")
    return node


def _chrome() -> str:
    for candidate in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(candidate)
        if found:
            return found
    default = Path("/opt/google/chrome/chrome")
    if default.exists():
        return str(default)
    raise SystemExit("a headless Chrome or Chromium is required to print the PDF")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--payload", default=str(PAYLOAD))
    parser.add_argument("--out", default=str(OUTPUT))
    args = parser.parse_args()

    payload_path = Path(args.payload)
    out_path = Path(args.out)
    payload = json.loads(payload_path.read_text())
    metadata = payload.get("metadata", {})
    if not metadata.get("target"):
        raise SystemExit(f"{payload_path} does not look like an analysis payload")

    with tempfile.TemporaryDirectory() as workdir:
        harness = Path(workdir) / "render.js"
        harness.write_text(HARNESS)
        html_path = Path(workdir) / "case-file.html"
        subprocess.run(
            [_node(), str(harness), str(APP_JS), str(payload_path), str(html_path)],
            check=True,
        )
        subprocess.run(
            [
                _chrome(),
                "--headless",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--print-to-pdf={out_path}",
                html_path.as_uri(),
            ],
            check=True,
            capture_output=True,
        )

    size = out_path.stat().st_size
    if size < 20_000:
        raise SystemExit(f"{out_path} is only {size} bytes; the print did not work")
    print(
        f"wrote {out_path} ({size} bytes) for {metadata.get('chain')} "
        f"{metadata.get('target')} blocks {metadata.get('from_block')}-{metadata.get('to_block')}"
    )


if __name__ == "__main__":
    main()
