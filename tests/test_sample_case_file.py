"""The sample case file the landing page serves has to be the shipped build's.

It is the document a firm is most likely to read, and it is a rendering of the
build rather than of the model: the ranking, the caveat beside it and the copy
around it all come from code that changes. It went stale once - stamped 28
December, carrying no provisional statement at all while showing five ranked
wallets - and nothing noticed, because a PDF is opaque to every other check.

So the served bytes are read back here and held to the build: the caveat the app
renders has to appear in it, the re-taken figure has to be the one in that
caveat, and the case in it has to be the documented one. Regenerating is one
command - ``python scripts/build_sample_case_file.py`` - and this test is what
makes forgetting it a failure rather than a quiet lie.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.services.ml.caveat import SHIPPED_CAVEAT

from pdf_text import extract_text

ROOT = Path(__file__).resolve().parents[1]
PDF = ROOT / "app" / "static" / "skelf-sample-case-file.pdf"
APP_JS = ROOT / "app" / "static" / "app.js"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"
ARTIFACT = ROOT / "app" / "data" / "ml" / "risk_model.json"


def squash(text: str) -> str:
    """Text with every space removed, for comparing across the PDF's line breaks.

    A printed line ends where the page ends, so a sentence arrives with its words
    glued together. Comparing squashed strings asks the question that matters -
    is this text in the file - without depending on where the layout wrapped it.
    """

    return re.sub(r"\s+", "", text)


@pytest.fixture(scope="module")
def served_text() -> str:
    assert PDF.exists(), "the landing page links a sample case file that is not in the bundle"
    return extract_text(PDF)


def shipped_sentence() -> str:
    """The provisional sentence as the served bundle builds it."""

    source = APP_JS.read_text()
    match = re.search(r"const PROVISIONAL_SENTENCE =\s*\n((?:\s*\"[^\"]*\"\s*\+?\s*\n)+)", source)
    assert match, "PROVISIONAL_SENTENCE is missing from the served bundle"
    parts = re.findall(r'"[^"]*"', match.group(1))
    return " ".join(json.loads(part) for part in parts)


def test_the_served_file_carries_the_shipped_provisional_sentence(served_text: str) -> None:
    sentence = shipped_sentence()
    assert squash(sentence) in squash(served_text), (
        "the served sample case file does not carry the provisional sentence the build "
        "renders; regenerate it with scripts/build_sample_case_file.py"
    )


def test_the_served_file_carries_the_re_taken_figure(served_text: str) -> None:
    """The figure in the file is the one the caveat states, not an older probe."""

    # The figure is taken from the sentence itself, so a re-taken number does not
    # need a second place updated - only a regenerated file.
    share = re.search(r"(\d+\.\d+)% land in the high band", shipped_sentence())
    assert share, "the shipped sentence no longer states the false-positive share"
    assert squash(f"{share.group(1)}% land in the high band") in squash(served_text)
    assert squash("has not been re-taken") not in squash(served_text)


def test_the_served_file_is_the_documented_case(served_text: str) -> None:
    payload = json.loads(PAYLOAD.read_text())
    metadata = payload["metadata"]
    assert metadata["target"] in served_text
    assert f"{metadata['from_block']} - {metadata['to_block']}" in served_text or (
        f"{metadata['from_block']}-{metadata['to_block']}" in served_text
    )


def test_the_served_file_shows_the_ranked_wallets(served_text: str) -> None:
    """A file that lost its ranking would pass the checks above and say nothing."""

    ranking = (json.loads(PAYLOAD.read_text()).get("ml_risk") or {}).get("ranking") or []
    assert ranking, "the stored payload has no ranking to render"
    for row in ranking[:3]:
        assert row["address"] in served_text


def test_the_served_file_carries_the_shipped_caveat(served_text: str) -> None:
    """The caveat is the artifact's own text, so a retrain forces a rebuild."""

    artifact = json.loads(ARTIFACT.read_text())
    assert artifact["caveat"] == SHIPPED_CAVEAT
    assert squash(SHIPPED_CAVEAT) in squash(served_text), (
        "the served sample case file does not carry the caveat the shipped artifact holds; "
        "regenerate it with scripts/build_sample_case_file.py"
    )
