"""The high band moved to 0.955 on the same rows, and it cost no detection.

The boundary is the line that decides whether a wallet is put in front of an
investigator as a likely scam wallet, so moving it is a claim about what the
model catches, not a display setting. The claim made when it moved was exact:
the same frozen rows, one fewer ordinary wallet in the band, no scam wallet
lost. This holds the artifact to that claim, and it fails if a later change to
the rows, the features or the boundary quietly turns it into a different
statement.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "app" / "data" / "ml" / "risk_model.json"
FROZEN = ROOT / "app" / "data" / "ml" / "frozen_set.json"
FULL_HISTORY = ROOT / "app" / "data" / "ml" / "frozen_full_history.json"

PREVIOUS_BAND = 0.947746
SHIPPED_BAND = 0.955


def _scores() -> list[tuple[float, int]]:
    artifact = json.loads(ARTIFACT.read_text())
    names = [feature["name"] for feature in artifact["features"]]
    mean = np.array([feature["mean"] for feature in artifact["features"]])
    scale = np.array([feature["scale"] for feature in artifact["features"]])
    weights = np.array([feature["weight"] for feature in artifact["features"]])
    rows = json.loads(FROZEN.read_text())["rows"]
    reread = {
        row["address"].lower(): row["score_full_history"]
        for row in json.loads(FULL_HISTORY.read_text())["rows"]
    }

    scored = []
    for row in rows:
        label = int(row["label"])
        full = reread.get(row["address"].lower())
        if full is not None:
            scored.append((full, label))
            continue
        z = (np.array([row["features"][name] for name in names]) - mean) / scale
        score = 1 / (1 + math.exp(-(artifact["intercept"] + float(z @ weights))))
        scored.append((score, label))
    return scored


def _counts(scored: list[tuple[float, int]], band: float) -> tuple[int, int]:
    flagged = [label for score, label in scored if score >= band]
    return sum(flagged), len(flagged) - sum(flagged)


def test_the_shipped_band_is_the_one_that_was_measured() -> None:
    artifact = json.loads(ARTIFACT.read_text())
    assert artifact["bands"]["high"] == SHIPPED_BAND
    assert artifact["decision_threshold"] == SHIPPED_BAND


def test_the_move_cost_no_detection_on_the_same_rows() -> None:
    scored = _scores()
    scam_before, ordinary_before = _counts(scored, PREVIOUS_BAND)
    scam_after, ordinary_after = _counts(scored, SHIPPED_BAND)

    assert (scam_before, ordinary_before) == (82, 14)
    assert (scam_after, ordinary_after) == (82, 13)
    assert scam_after == scam_before, "the band move lost a scam wallet, so it is not the free step"
    assert ordinary_after == ordinary_before - 1


def test_only_an_ordinary_wallet_sits_between_the_two_boundaries() -> None:
    """This is why the move was free: nothing real lived in the gap."""

    between = [label for score, label in _scores() if PREVIOUS_BAND <= score < SHIPPED_BAND]
    assert between == [0], f"a scam wallet sits between the boundaries: {between}"
