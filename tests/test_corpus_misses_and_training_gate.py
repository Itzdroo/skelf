"""A miss is recorded with a reason, and the corpus refuses to train on too little.

Both halves matter. A miss with no reason is a dead end, and a model fitted to a
handful of cases is a model that has learned the handful.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def test_a_miss_names_the_reason_the_run_gave() -> None:
    from score_corpus import _miss_reason

    assert "empty" in _miss_reason({"nodes": 0}, [])
    assert "token read returned nothing" in _miss_reason(
        {"nodes": 91}, ["No token transfers in this window, and the native ETH read could not be completed"]
    )
    assert "address budget" in _miss_reason({"nodes": 91}, ["trace address cap of 400 reached at depth 2"])
    assert "contract" in _miss_reason({"nodes": 91}, ["0xabc is a contract, so it was not walked as a wallet"])
    assert "does not say why" in _miss_reason({"nodes": 91}, ["something else entirely"])


def test_the_trainer_refuses_a_corpus_this_small_and_says_what_it_needs() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "train_from_corpus.py"), "--json"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert result.returncode == 3, result.stderr
    payload = json.loads(result.stdout)
    assert payload["ready"] is False
    assert payload["shortfall"]["incidents"] > 0
    assert payload["shortfall"]["labelled_wallets"] > 0
    assert payload["shortfall"]["misses"] > 0
    assert "refusing to fit a model" in result.stderr
