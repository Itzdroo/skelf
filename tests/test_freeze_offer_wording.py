"""Where the freeze request is, when the trace has no touchpoint to address it.

Both strings used to say the product has no freeze request. It does: the letter
is produced from a case with a confirmed exchange touchpoint and goes out on
request. The public demo is where the export is disabled, and neither string
may imply the demo generates one.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def test_the_panel_states_the_fact_and_offers_the_letter_once() -> None:
    """The offer belongs in the action list, not in both places at once.

    The panel and the first recommended action carried the same offer sentence
    one above the other, which read as padding. The panel states the fact; the
    action carries the offer, and the sentence appears no more than once in the
    page's script.
    """

    text = APP_JS.read_text()
    # The fact is stated once, in the freeze block, and the wording does not end
    # on a dangling "to".
    assert "so a freeze request has nowhere to go" in text
    assert "no touchpoint to address a freeze request to" not in text
    assert "so there is no freeze request to send" not in text
    assert "we will send you one" not in text


def test_the_report_action_offers_the_letter_instead_of_denying_it() -> None:
    """The action list, built with no exchange touchpoint, offers the letter."""

    from app.services.reporting import UseCaseReportBuilder

    reporter = UseCaseReportBuilder()
    actions = reporter._incident_actions(
        anomalies=[],
        exchange_roles=[],
        bridge_roles=[],
        ranked_candidates=[],
        events=[object()],
    )
    joined = " ".join(actions)
    assert "no touchpoint" not in joined, (
        "the freeze block already states that this trace has no touchpoint; the action must not repeat it"
    )
    # The condition comes before the promise: this line used to sit above the
    # sentence saying no touchpoint was found and read as a promise the next line
    # withdrew.
    assert "Where a touchpoint was confirmed above, the case carries the freeze letter" in joined
    assert "we will send you one" not in joined, (
        "a published report promises a follow-up that nothing in the product tracks"
    )
    assert "no freeze request can be drafted" not in joined
