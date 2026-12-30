"""The corpus labels come from published sources, not from our assumptions.

A case file is only worth scoring against if the wallets in it are established by
something outside this repository. This holds the file to that: every entry names
a source with a URL, a window, a start address, and at least one labelled wallet.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "corpus" / "cases.json"


def test_every_case_is_labelled_and_sourced() -> None:
    data = json.loads(CORPUS.read_text())
    cases = data["cases"]
    assert cases, "the corpus is empty"
    for case in cases:
        assert case["reached"], f"{case['id']} labels no wallet"
        assert case["source"].get("url"), f"{case['id']} has no source URL"
        assert case["source"].get("states"), f"{case['id']} does not quote what its source states"
        assert case["start"], f"{case['id']} has no start address"
        assert case["to_block"] >= case["from_block"]


def test_swerve_is_in_the_corpus_with_the_published_labels() -> None:
    """The first entry, checked against the source it names: the attacker's
    wallet and the pool a complaint would start from."""

    cases = {case["id"]: case for case in json.loads(CORPUS.read_text())["cases"]}
    swerve = cases["swerve-2026-12-28"]
    assert swerve["start"] == "0x329239599afb305da0a2ec69c58f8a6697f9f88d"
    assert "0xb929c7215c0ec8ebad5fbf73b1da63bccfff1896" in [wallet.lower() for wallet in swerve["reached"]]
    assert "DeFiHackLabs" in swerve["source"]["publisher"]
