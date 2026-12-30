"""The card's false-positive figure has to be the shipped build's own number.

The card once quoted a probe taken before the frozen set and the read-path
change, which made the shipped model look better on the population it is most
likely to flag by mistake. Re-taking it moved the figure by a factor of about
two and a half. A number that only moves when someone remembers to re-take it
will drift again, so the card's paragraph is held to a computation here: the
artifact scores the frozen set's own ordinary wallets, and the words have to
match the arithmetic.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.services.ml.model import RiskModel

ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / "app" / "data" / "ml" / "MODEL_CARD.md"
ARTIFACT = ROOT / "app" / "data" / "ml" / "risk_model.json"
FROZEN = ROOT / "app" / "data" / "ml" / "frozen_set.json"
FULL_HISTORY = ROOT / "app" / "data" / "ml" / "frozen_full_history.json"


def _measure() -> dict[str, float]:
    """Every ordinary and scam row, with the censored rows on full histories.

    The set's own rows stop at a 100-transfer cap, and the wallets that ran past
    it were the busiest ordinary ones. The re-read in frozen_full_history.json
    covers them, so the rate here is measured on the whole set rather than on the
    half that happened to fit.
    """

    model = RiskModel.load(ARTIFACT)
    rows = json.loads(FROZEN.read_text())["rows"]
    reread = {
        row["address"].lower(): row["score_full_history"]
        for row in json.loads(FULL_HISTORY.read_text())["rows"]
    }
    score = lambda row: model.score(row["features"])[0]  # noqa: E731
    def value(row):
        return reread.get(row["address"].lower(), score(row))

    ordinary = [value(row) for row in rows if int(row["label"]) == 0]
    scam = [value(row) for row in rows if int(row["label"]) == 1]
    censored_ordinary = [
        reread[row["address"].lower()]
        for row in rows
        if int(row["label"]) == 0 and row.get("censored") and row["address"].lower() in reread
    ]

    return {
        "ordinary_count": len(ordinary),
        "ordinary_mean": sum(ordinary) / len(ordinary),
        "ordinary_median": sorted(ordinary)[len(ordinary) // 2],
        "ordinary_high_share": 100 * sum(1 for s in ordinary if s >= model.high_band) / len(ordinary),
        "scam_high_share": 100 * sum(1 for s in scam if s >= model.high_band) / len(scam),
        "censored_ordinary_count": len(censored_ordinary),
        "censored_ordinary_mean": sum(censored_ordinary) / len(censored_ordinary),
        "censored_ordinary_high_share": 100
        * sum(1 for s in censored_ordinary if s >= model.high_band)
        / len(censored_ordinary),
        "censored_ordinary_high_share_truncated": 100
        * sum(
            1
            for row in rows
            if int(row["label"]) == 0 and row.get("censored") and model.score(row["features"])[0] >= model.high_band
        )
        / len(censored_ordinary),
    }


def _card() -> str:
    return re.sub(r"\s+", " ", CARD.read_text())


def test_the_header_quotes_the_shipped_builds_measurement() -> None:
    measured = _measure()
    text = _card()

    match = re.search(r"(\d+) ordinary wallets from the frozen set.*?([\d.]+)% of them in the\s+high band", text)
    assert match, "the card's header no longer states the re-taken measurement"
    assert int(match.group(1)) == measured["ordinary_count"]
    assert float(match.group(2)) == round(measured["ordinary_high_share"], 1)


def test_the_re_taken_paragraph_matches_the_computation() -> None:
    measured = _measure()
    text = _card()

    match = re.search(
        r"([\d.]+)% land in the high band against ([\d.]+)% of the\s+set's scam wallets",
        text,
    )
    assert match, "the re-taken paragraph is missing or reworded"
    assert float(match.group(1)) == round(measured["ordinary_high_share"], 1)
    assert float(match.group(2)) == round(measured["scam_high_share"], 1)

    censored = re.search(
        r"ordinary high-band share goes from ([\d.]+)% to ([\d.]+)%", text
    )
    assert censored, "the censored rows are no longer compared before and after the re-read"
    assert float(censored.group(1)) == round(measured["censored_ordinary_high_share_truncated"], 1)
    assert float(censored.group(2)) == round(measured["censored_ordinary_high_share"], 1)


def test_the_superseded_probe_is_not_quoted_as_the_shipped_figure() -> None:
    """The old number may stay as history, but never as the current rate."""

    text = _card()

    # The old number may stay as history, but every place it appears has to say
    # which build it came from, so nobody can quote it as the shipped rate.
    occurrences = list(re.finditer(r"0\.12", text))
    assert occurrences, "the superseded probe should still be recorded"
    for match in occurrences:
        window = text[max(0, match.start() - 220) : match.end() + 220]
        assert "16 December" in window or "probe" in window, (
            "the superseded probe is quoted without saying it is superseded"
        )


def test_the_shipped_sentence_quotes_the_measurement() -> None:
    """The line a reader meets beside a score carries the re-taken figure."""

    measured = _measure()
    source = (ROOT / "app" / "static" / "app.js").read_text()

    match = re.search(r'const PROVISIONAL_SENTENCE =\s*\n((?:\s*"[^"]*"\s*\+?\s*\n)+)', source)
    assert match, "PROVISIONAL_SENTENCE is missing from the served bundle"
    sentence = re.sub(r"\s*\+\s*\n\s*", " ", match.group(1))
    sentence = " ".join(json.loads(part) for part in re.findall(r'"[^"]*"', sentence))

    assert f"{measured['ordinary_count']} ordinary wallets" in sentence
    assert f"{round(measured['ordinary_high_share'], 1)}%" in sentence
    # The superseded probe's words must not survive in the shipped line.
    assert "16 December 2026" not in sentence
    assert "has not been re-taken" not in sentence
