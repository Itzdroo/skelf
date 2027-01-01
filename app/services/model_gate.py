"""Whether this build can rank at all, and whether it may run without ranking.

The ranking model lives in a private package, ``skelf_ml``. Two builds meet this
module:

- the deployed service, which has the package and sets ``SKELF_REQUIRE_MODEL=1``.
  If the package is ever missing there, it must refuse to start rather than serve
  a case with no ranking.
- a clone of the public repository, which has no package. It traces, draws the
  graph, finds the exit hop and writes the report, and says on the page that no
  wallet is scored and why. A tool nobody can run is not an open tool.

One code path, and the difference is one environment variable.
"""

from __future__ import annotations

import os

try:  # the private package
    from skelf_ml import MlRiskEngine
    from skelf_ml import ranking_supported as _ranking_supported
except ImportError:  # a clone without the private package, not a broken deploy
    MlRiskEngine = None  # type: ignore[assignment,misc]

    def _ranking_supported(chain: str) -> bool:  # noqa: ARG001
        return False


MODEL_INSTALLED = MlRiskEngine is not None

NOT_INSTALLED_NOTE = (
    "No wallet is scored on this case: the ranking model is not installed in this build. "
    "The trace, the graph, the exit hop and the report are complete; only the ranking is "
    "missing, and nothing here ranks anything."
)

MODEL_NOT_INSTALLED_POINTER = (
    "No wallet is scored in this build - the ranking model is not installed - so read the exit hop "
    "and the rule findings rather than a ranking."
)


def ranking_supported(chain: str) -> bool:
    """Whether a case on this chain gets a ranking, in this build."""

    return MODEL_INSTALLED and _ranking_supported(chain)


def require_model(required: bool | None = None, installed: bool | None = None) -> None:
    """Stop a deployment that demands a ranking this build cannot produce.

    ``required`` defaults to the ``SKELF_REQUIRE_MODEL`` environment variable and
    ``installed`` to this build's own state; both are arguments so the decision
    can be tested without reinstalling a package.
    """

    if required is None:
        required = os.getenv("SKELF_REQUIRE_MODEL", "").strip().lower() in {"1", "true", "yes", "on"}
    if installed is None:
        installed = MODEL_INSTALLED
    if required and not installed:
        raise RuntimeError(
            "SKELF_REQUIRE_MODEL is set but skelf_ml is not installed: this deployment must "
            "never serve a case without a ranking. Install the private package, or unset "
            "SKELF_REQUIRE_MODEL to run a clone that says it does not rank."
        )


def unranked_assessment(chain: str, exit_hop=None):
    """The assessment a build with no model sends: the exit hop, and no scores.

    The model fields are filled with words that are true of this build rather
    than with a version number it does not have.
    """

    from app.models.schemas import MlRiskAssessment

    return MlRiskAssessment(
        chain=chain,
        model_name="not installed",
        model_version="none",
        trained_on="",
        feature_schema_version="",
        decision_threshold=0.0,
        exit_hop=exit_hop,
        ranking=[],
        note=NOT_INSTALLED_NOTE,
        ranking_installed=False,
    )
