"""Render a written case file from its HTML.

The case studies on the site are documents a person wrote, not payloads the app
prints: the Swerve file carries the public record, what the trace shows, and what
it does not prove. Until now the only copy of it in the repository was the PDF, so
a correction meant rebuilding the document from a PDF's extracted text. This
script and the HTML beside it are what make the next correction a one-line edit:

    python scripts/render_case_file.py docs/case-files/swerve-2026-12.html \
        site/assets/swerve-case-file-2026-12-v2.pdf

It needs ``wkhtmltopdf``, the tool the served file was made with, so the output
stays in the same family as the file the site already links. A new filename per
revision: the assets are served immutable and old copies stay pinned in caches, so
a corrected file is published beside the old one rather than over it.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", help="the HTML to render")
    parser.add_argument("output", help="the PDF to write")
    args = parser.parse_args()

    source = Path(args.source)
    output = Path(args.output)
    if not source.exists():
        raise SystemExit(f"no such source: {source}")
    if output.exists():
        raise SystemExit(
            f"{output} already exists. Case-file assets are served immutable and old copies stay "
            "pinned in caches, so a correction is published under a new name rather than over this one."
        )
    binary = shutil.which("wkhtmltopdf")
    if binary is None:
        raise SystemExit("wkhtmltopdf is not installed; it is the tool the served files are made with")

    output.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [binary, "--enable-local-file-access", "--quiet", str(source), str(output)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"wkhtmltopdf failed: {result.stderr.strip()[:400]}")
    print(f"wrote {output} ({output.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
