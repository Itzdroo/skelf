"""A ranked row has to add up.

The exported document showed three of the six weighted contributions and called
them what produced the score. On the live sample file two rows showed the same
three drivers, summed to the same log-odds, and printed 0.9359 medium against
0.7833 low, because the other three contributions were not in the artefact at
all. An investigator signing a charge sheet has to be able to add it up, so the
row now carries every contribution and the intercept, and this test proves the
arithmetic reconciles.
"""

from __future__ import annotations

import math

from pathlib import Path

from app.services.ml.model import FEATURE_NAMES, RiskModel

MODEL_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "ml" / "risk_model.json"


def load_model() -> RiskModel:
    return RiskModel.load(MODEL_PATH)


def _sigmoid(logit: float) -> float:
    logit = max(-60.0, min(60.0, logit))
    return 1.0 / (1.0 + math.exp(-logit))


def test_every_feature_is_carried_and_the_arithmetic_reconciles() -> None:
    model: RiskModel = load_model()
    # Off the means by a quarter of a scale each, so every contribution is
    # non-trivial without saturating the sigmoid into a rounded 0 or 1.
    features = {name: model.means[name] + 0.25 * model.scales[name] for name in FEATURE_NAMES}
    probability, drivers = model.score(features)

    assert len(drivers) == len(FEATURE_NAMES), "the model scores every feature it was fitted on"
    weighted = [driver for driver in drivers if abs(driver.contribution) > 1e-12]
    assert len(weighted) == 6, "six of the thirteen features carry a weight; the rest are zero"
    total = model.intercept + sum(driver.contribution for driver in drivers)
    assert math.isclose(_sigmoid(total), probability, abs_tol=1e-6), (
        "intercept plus every contribution is the log-odds the score came from"
    )


def test_a_ranked_row_carries_six_contributions_and_an_intercept() -> None:
    from app.models.schemas import MlRiskDriver, MlWalletRisk

    model: RiskModel = load_model()
    probability, drivers = model.score({name: model.means[name] + 0.25 * model.scales[name] for name in FEATURE_NAMES})
    row = MlWalletRisk(
        rank=1,
        address="0x" + "11" * 20,
        score=probability,
        band="low",
        explanation="Ranked on: nothing",
        contributions=[
            MlRiskDriver(
                feature=driver.feature,
                label=driver.label,
                value=driver.value,
                weight=driver.weight,
                contribution=round(driver.contribution, 6),
                direction="raises" if driver.raises else "lowers",
            )
            for driver in drivers
        ],
        intercept=round(float(model.intercept), 6),
    )
    assert len(row.contributions) == len(FEATURE_NAMES)
    reconciled = row.intercept + sum(entry.contribution for entry in row.contributions)
    assert math.isclose(_sigmoid(reconciled), row.score, abs_tol=1e-5), (
        f"{reconciled} does not reconcile to the score {row.score}"
    )
