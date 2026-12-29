"""The claims that ship belong to the model, and live in one place.

Tonight produced four versions of the same failure: a number that came from the
drawing rather than the data, a model card holding two contradictory claims, a
setting that silently decided behaviour, and a trainer that would overwrite the
shipped caveat with a shorter one on the next retrain. Each was a second place
where the truth lived. These tests hold the caveat and the provisional flag to
one place each.
"""

import json
import re
from pathlib import Path

from app.services.ml.caveat import PROVISIONAL, SHIPPED_CAVEAT

ARTIFACT = Path(__file__).resolve().parents[1] / "app" / "data" / "ml" / "risk_model.json"
TRAINER = Path(__file__).resolve().parents[1] / "scripts" / "ml" / "train.py"
CARD = Path(__file__).resolve().parents[1] / "app" / "data" / "ml" / "MODEL_CARD.md"


def kept_copy(artifact: dict) -> Path:
    return ARTIFACT.parent / "models" / f"risk_model-{artifact['version']}.json"


def test_shipped_artifact_carries_the_caveat_constant() -> None:
    artifact = json.loads(ARTIFACT.read_text())
    assert artifact["caveat"] == SHIPPED_CAVEAT


def test_kept_copy_of_the_shipped_version_carries_the_caveat_constant() -> None:
    """The kept copy of the shipped version must not tell a different story."""

    artifact = json.loads(ARTIFACT.read_text())
    versioned = kept_copy(artifact)
    assert versioned.exists(), f"no kept copy of the shipped version {artifact['version']}"
    assert json.loads(versioned.read_text())["caveat"] == SHIPPED_CAVEAT


def test_shipped_artifact_carries_the_provisional_flag() -> None:
    artifact = json.loads(ARTIFACT.read_text())
    assert artifact["provisional"] is PROVISIONAL


def test_kept_copy_carries_the_provisional_flag() -> None:
    artifact = json.loads(ARTIFACT.read_text())
    assert json.loads(kept_copy(artifact).read_text())["provisional"] is PROVISIONAL


def test_trainer_writes_the_constants_rather_than_its_own_text() -> None:
    """A source check, because the trainer needs labelled rows to run at all."""

    source = TRAINER.read_text()
    assert "from app.services.ml.caveat import PROVISIONAL, SHIPPED_CAVEAT" in source
    assert '"caveat": SHIPPED_CAVEAT' in source
    assert '"provisional": PROVISIONAL' in source


def _card_weight_rows(card: str) -> dict[str, str]:
    """The card's weight table, as name -> the figure it prints."""

    rows: dict[str, str] = {}
    for line in card.splitlines():
        match = re.match(r"\|\s*[^|]+?\(`([a-z_]+)`\)\s*\|\s*([+-]?[0-9.]+)\s*\|", line)
        if match:
            rows[match.group(1)] = match.group(2)
    return rows


def test_model_card_weights_match_the_shipped_artifact() -> None:
    """The card is the only place these numbers are written by hand.

    #105 repaired a card that had documented an earlier build for weeks: the
    intercept, the weights, the training counts and the sample size all
    disagreed with the artifact the API serves. Nothing read the card, so
    nothing failed. This reads it.
    """

    artifact = json.loads(ARTIFACT.read_text())
    card = CARD.read_text()

    printed = _card_weight_rows(card)
    weighted = {f["name"]: f"{f['weight']:+.3f}" for f in artifact["features"] if f["weight"]}
    assert printed == weighted, (
        "the card's weight table does not match the shipped artifact: "
        f"card={printed} artifact={weighted}"
    )

    intercept = re.search(r"Intercept \+([0-9.]+)\.", card)
    assert intercept, "the card no longer states its intercept"
    assert float(intercept.group(1)) == round(artifact["intercept"], 3)


def test_model_card_quotes_the_artifact_training_sentence() -> None:
    """The counts the card reports are the artifact's own words, not a retelling.

    They read 196 against 99 for weeks while the artifact said 147 against 135,
    and the card's own held-out section said 147 two paragraphs further down.
    """

    artifact = json.loads(ARTIFACT.read_text())
    card = CARD.read_text()
    assert artifact["trained_on"] in card, "the card does not quote the artifact's trained_on sentence"


def test_model_card_sample_and_holdout_match_the_artifact_metrics() -> None:
    artifact = json.loads(ARTIFACT.read_text())
    metrics = artifact["metrics"]
    card = CARD.read_text()

    stated = re.search(r"(\d+) wallets, (\d+) of them held out", card)
    assert stated, "the card no longer states its sample and held-out sizes"
    assert int(stated.group(1)) == metrics["labelled_wallets"]
    assert int(stated.group(2)) == metrics["holdout_wallets"]

    # The labelled count is the two classes added together, and the positives
    # count is the scam class, so a drift in either shows up here as well.
    assert metrics["positives"] < metrics["labelled_wallets"]
    assert f"- {metrics['positives']} scam/phishing wallets" in card


def test_model_card_names_every_rejected_feature() -> None:
    artifact = json.loads(ARTIFACT.read_text())
    card = CARD.read_text()
    rejected = [f["name"] for f in artifact["features"] if not f["weight"]]
    assert rejected
    missing = [name for name in rejected if f"`{name}`" not in card]
    assert not missing, f"the card does not name these zero-weight features: {missing}"


def test_the_provisional_flag_reaches_the_response_schema() -> None:
    """A flag only the artifact and the card carry is a claim nobody reading a
    ranking ever sees. The API field is what the panel and the case file read."""

    from app.models.schemas import MlRiskAssessment
    from app.services.ml.model import RiskModel

    artifact = json.loads(ARTIFACT.read_text())
    model = RiskModel.load(ARTIFACT)
    assert model.provisional is PROVISIONAL
    assert "provisional" in MlRiskAssessment.model_fields
    assert artifact["provisional"] is PROVISIONAL
