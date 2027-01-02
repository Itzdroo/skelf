"""Rebuild the sample case files the landing page serves.

``app/static/skelf-sample-case-file.pdf`` and
``app/static/skelf-sample-case-file-tron.pdf`` are the documents a firm is most
likely to read: the landing page links them and outreach points people straight
at them. Each is a real case file for one documented case - the Ethereum wallet
whose trace ranks the wallets downstream of it, and the Kyrrex TRON hot wallet
traced to the published attacker - rendered by the same function the app's
export uses, so each shows the case the way a visitor would print it.

That makes them copies of the build, and they go stale the moment the build
changes. Regenerate them whenever the report copy, the model artifact or the
caveat changes, and commit the result with that change:

    python scripts/build_sample_case_file.py             # both documents
    python scripts/build_sample_case_file.py --case tron # one of them

The payloads are the API responses for the documented cases, stored in
``app/data/sample_case.json`` and ``app/data/sample_case_tron.json`` so a file
is reproducible without going back to the chain. Needs ``node`` (to run the
page's own renderer) and a headless Chrome or Chromium (to print it).
``tests/test_sample_case_file.py`` and ``tests/test_published_case_files.py``
read the served PDFs back and fail if one no longer carries the shipped caveat
or the sentences the build writes today, so a stale file cannot be committed
quietly.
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

# One entry per published document. The payload is the API response the
# documented case produced; the output is the file the site links.
CASES = {
    "ethereum": {
        "payload": ROOT / "app" / "data" / "sample_case.json",
        "output": ROOT / "app" / "static" / "skelf-sample-case-file.pdf",
    },
    "tron": {
        "payload": ROOT / "app" / "data" / "sample_case_tron.json",
        "output": ROOT / "app" / "static" / "skelf-sample-case-file-tron.pdf",
    },
}
PAYLOAD = CASES["ethereum"]["payload"]
OUTPUT = CASES["ethereum"]["output"]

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
  "titleCase", "formatAmount", "shortAddress", "shortBuild", "dedupeFindings", "nativeMark",
  "provenanceLines", "copyForRender", "mergeCandidates", "combinedClause", "buildReportHtml",
];
const constants = src.match(/const PROVISIONAL_SENTENCE =\\n([\\s\\S]*?);\\n/);
const ordering = src.match(/const ORDERING_SENTENCE =\\n([\\s\\S]*?);\\n/);
if (!ordering) throw new Error("ORDERING_SENTENCE not found");
if (!constants) throw new Error("PROVISIONAL_SENTENCE not found");

// The copy module is loaded first and given a global to attach to, because the
// page's own renderer reads window.skelfCopy for the sentences it prints. Without
// it the render threw "window is not defined" and the one command this file
// documents did not run at all - so the sample PDF could only ever get staler.
global.window = global;
new Function("window", fs.readFileSync(appPath.replace(/app\\.js$/, "copy.js"), "utf8"))(global.window);

const body = names.map(extract).join("\\n\\n");
const build = new Function(
  `const PROVISIONAL_SENTENCE =\\n${constants[1]};\\nconst ORDERING_SENTENCE =\\n${ordering[1]};\\n` +
    body +
    "\\nreturn { buildReportHtml };"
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
    parser.add_argument(
        "--case",
        choices=sorted(CASES) + ["both"],
        default="both",
        help="which documented case to rebuild; both by default",
    )
    parser.add_argument("--payload", default=None, help="override the stored payload")
    parser.add_argument("--out", default=None, help="override the PDF path")
    args = parser.parse_args()

    names = sorted(CASES) if args.case == "both" else [args.case]
    if args.payload or args.out:
        # An explicit path builds one document. With no --case it is the Ethereum
        # one, which is what this script built before the TRON case existed, so a
        # command written against the old interface still means what it meant.
        name = "ethereum" if args.case == "both" else args.case
        payload_path = Path(args.payload or CASES[name]["payload"])
        out_path = Path(args.out or CASES[name]["output"])
        build_one(payload_path, out_path)
        return
    for name in names:
        build_one(CASES[name]["payload"], CASES[name]["output"])


def render_html(payload_path: Path, out_path: Path) -> None:
    """Write the case file's HTML, rendered by the page's own renderer.

    Needs only node. The tests use this to read what a payload actually prints
    without paying for a Chrome run.
    """
    payload = json.loads(payload_path.read_text())
    if not payload.get("metadata", {}).get("target"):
        raise SystemExit(f"{payload_path} does not look like an analysis payload")

    with tempfile.TemporaryDirectory() as workdir:
        harness = Path(workdir) / "render.js"
        harness.write_text(HARNESS)
        subprocess.run(
            [_node(), str(harness), str(APP_JS), str(payload_path), str(out_path)],
            check=True,
        )


def build_one(payload_path: Path, out_path: Path) -> None:
    payload = json.loads(payload_path.read_text())
    metadata = payload.get("metadata", {})

    with tempfile.TemporaryDirectory() as workdir:
        html_path = Path(workdir) / "case-file.html"
        render_html(payload_path, html_path)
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

    # Each revision is published under a pinned name because the assets are
    # served immutable, and every older name carries the current bytes so a
    # document that was wrong once does not stay wrong for whoever holds the old
    # link. Copying here keeps the pinned names in step with a rebuild; the list
    # is whatever revision files exist, so the two cannot drift.
    for pinned in sorted(out_path.parent.glob(f"{out_path.stem}-v*.pdf")):
        shutil.copyfile(out_path, pinned)

    size = out_path.stat().st_size
    if size < 20_000:
        raise SystemExit(f"{out_path} is only {size} bytes; the print did not work")
    print(
        f"wrote {out_path} ({size} bytes) for {metadata.get('chain')} "
        f"{metadata.get('target')} blocks {metadata.get('from_block')}-{metadata.get('to_block')}"
    )


if __name__ == "__main__":
    main()
