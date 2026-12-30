"""The card's ranking numbers, in the units the tool is used in.

A band tells you whether a wallet crossed a line; the product's job is an order.
These numbers answer the question an investigator asks - is the right wallet near
the top - and they are the ones a separation feature has to move, so they are
computed here from the frozen set and the full-history rows rather than typed
into the card by hand.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / "app" / "data" / "ml" / "MODEL_CARD.md"
ARTIFACT = ROOT / "app" / "data" / "ml" / "risk_model.json"
FROZEN = ROOT / "app" / "data" / "ml" / "frozen_set.json"
FULL_HISTORY = ROOT / "app" / "data" / "ml" / "frozen_full_history.json"


def _ranked() -> list[tuple[float, int]]:
    artifact = json.loads(ARTIFACT.read_text())
    names = [feature["name"] for feature in artifact["features"]]
    mean = np.array([feature["mean"] for feature in artifact["features"]])
    scale = np.array([feature["scale"] for feature in artifact["features"]])
    weights = np.array([feature["weight"] for feature in artifact["features"]])
    reread = {
        row["address"].lower(): row["score_full_history"]
        for row in json.loads(FULL_HISTORY.read_text())["rows"]
    }

    scored = []
    for row in json.loads(FROZEN.read_text())["rows"]:
        label = int(row["label"])
        full = reread.get(row["address"].lower())
        if full is not None:
            scored.append((full, label))
            continue
        z = (np.array([row["features"][name] for name in names]) - mean) / scale
        scored.append((1 / (1 + math.exp(-(artifact["intercept"] + float(z @ weights)))), label))
    return sorted(scored, key=lambda pair: -pair[0])


def _metrics() -> dict[str, float]:
    ranked = _ranked()
    scam = sum(1 for _s, label in ranked if label == 1)
    out: dict[str, float] = {"rows": len(ranked), "scam": scam}
    for k in (1, 3, 5, 10, 25):
        hits = sum(1 for _s, label in ranked[:k] if label == 1)
        out[f"precision_at_{k}"] = round(hits / k, 1)
        out[f"recall_at_{k}"] = round(100 * hits / scam, 1)
    ranks = [index for index, (_s, label) in enumerate(ranked, start=1) if label == 1]
    out["median_rank"] = ranks[len(ranks) // 2]
    out["median_rank_share"] = round(100 * out["median_rank"] / len(ranked), 1)
    out["top_10"] = sum(1 for rank in ranks if rank <= 10)
    out["top_25"] = sum(1 for rank in ranks if rank <= 25)
    out["top_50"] = sum(1 for rank in ranks if rank <= 50)
    return out


def test_the_card_states_the_measured_ranking_numbers() -> None:
    measured = _metrics()
    card = re.sub(r"\s+", " ", CARD.read_text())

    assert (
        f"precision@1 / @3 / @5 / @10 | "
        f"{measured['precision_at_1']:.1f} / {measured['precision_at_3']:.1f} / "
        f"{measured['precision_at_5']:.1f} / {measured['precision_at_10']:.1f}"
    ) in card
    assert (
        f"recall@1 / @3 / @5 / @10 | "
        f"{measured['recall_at_1']:.1f} / {measured['recall_at_3']:.1f} / "
        f"{measured['recall_at_5']:.1f}% / {measured['recall_at_10']:.1f}%"
    ) in card
    assert (
        f"median rank {measured['median_rank']} of {measured['rows']} "
        f"({measured['median_rank_share']}% down)"
    ) in card
    assert (
        f"{measured['top_10']} / {measured['top_25']} / {measured['top_50']} of {measured['scam']}"
    ) in card


def test_the_ranking_beats_the_base_rate_where_the_card_says_it_does() -> None:
    """The card says the advantage starts around rank ten, and that is what is checked.

    The top of this list is below the base rate - ordinary wallets that look
    scam-like score highest - so a test that only demanded "better than chance"
    somewhere would let the card say something the data does not.
    """

    measured = _metrics()
    base_rate = measured["scam"] / measured["rows"]
    assert measured["precision_at_10"] < base_rate, "the card says the top ten is below the base rate"
    assert measured["precision_at_25"] > base_rate
    assert measured["top_50"] / 50 > base_rate
