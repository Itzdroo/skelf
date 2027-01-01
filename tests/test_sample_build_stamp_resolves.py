"""A build stamp exists to be checked, so every stored payload's stamp resolves.

The TRON sample file carried BUILD 3CF89AC, typed by hand when the payload could
not be regenerated because the provider was throttling. No such commit exists.
The stamp had passed every test it had, because the tests asked what the document
said and not whether it was true. One line against git would have caught it, and
it catches every future version of the same mistake.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAYLOADS = sorted((ROOT / "app" / "data").glob("sample_case*.json"))


def _stamp(path: Path) -> str:
    payload = json.loads(path.read_text())
    return str((payload.get("metadata") or {}).get("build") or "").strip()


@pytest.mark.parametrize("path", PAYLOADS, ids=lambda p: p.name)
def test_the_stored_payload_names_a_commit_that_exists(path: Path):
    stamp = _stamp(path)
    assert stamp, f"{path.name} carries no build stamp at all"
    assert stamp.lower() != "unknown", f"{path.name} says UNKNOWN, which cannot be checked"

    if not shutil.which("git"):
        pytest.skip("git is not available to resolve the stamp")
    exists = subprocess.run(
        ["git", "cat-file", "-e", f"{stamp}^{{commit}}"],
        cwd=ROOT, capture_output=True,
    )
    assert exists.returncode == 0, (
        f"{path.name} names build {stamp}, which is not a commit in this repository. "
        "A stamp that cannot be looked up is worse than none: regenerate the payload "
        "from a running build (BUILD_ID) rather than typing a value."
    )
