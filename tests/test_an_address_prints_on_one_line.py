"""An address is the one thing a reader copies out of a case file.

In the published sample files every address in the ranking table broke across
three lines - "0xcf86b3a45654F / D54810ea19ea31b / 9cf104DA349e" - because the
cell carried word-break: break-all and the column was narrower than a
42-character address. A broken address cannot be copied, pasted into an explorer
or compared against anything, so the document could not do the one job it has.
The TRON sample broke its 34-character addresses the same way.

The check reads the printed page rather than the stylesheet, because a CSS rule
is not the thing that has to be true. It uses pdftotext, which lays text out the
way the page shows it: the same address that appears as one run in a fixed file
appears as three lines in a broken one. The project's own extractor is not used
here - it joins the text in draw order and therefore cannot see a wrap at all,
which is how this fault passed a green suite.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "skelf-sample-case-file.pdf": ROOT / "app" / "data" / "sample_case.json",
    "skelf-sample-case-file-tron.pdf": ROOT / "app" / "data" / "sample_case_tron.json",
}


def _addresses(payload: dict) -> list[str]:
    found: list[str] = []
    ml = payload.get("ml_risk") or {}
    found += [row["address"] for row in (ml.get("ranking") or []) if row.get("address")]
    found += [row["address"] for row in (ml.get("recipients") or []) if row.get("address")]
    if (ml.get("exit_hop") or {}).get("address"):
        found.append(ml["exit_hop"]["address"])
    report = payload.get("report") or {}
    found += [row["address"] for row in (report.get("ranked_dispersal_candidates") or []) if row.get("address")]
    seen, unique = set(), []
    for address in found:
        if address.lower() not in seen:
            seen.add(address.lower())
            unique.append(address)
    return unique


@pytest.mark.parametrize("pdf", sorted(CASES), ids=lambda name: name)
def test_no_address_is_split_across_lines(pdf: str):
    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext is not installed, and the project's own extractor cannot see a wrap")
    text = subprocess.run(
        ["pdftotext", str(ROOT / "app" / "static" / pdf), "-"],
        capture_output=True, text=True, check=True,
    ).stdout
    payload = json.loads(CASES[pdf].read_text())
    addresses = _addresses(payload)
    assert addresses, f"{pdf}: the payload names no addresses, so this test proves nothing"
    broken = [address for address in addresses if address not in text]
    assert not broken, (
        f"{pdf} splits {len(broken)} of {len(addresses)} addresses across lines, so they cannot be "
        f"copied: {broken[:3]}. Fix the report's address cell and regenerate the file "
        "(scripts/build_sample_case_file.py)."
    )
