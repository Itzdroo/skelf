"""The reconstruction sentence must not say the trail starts at a finding's wallet.

The documented case reported "Reconstructed exploit dispersal from the traced
wallet, within block 16905894. The one finding names 0xa3e8Af..., so the trail is
read from there." The trail is read from the root the complainant gave; 0xa3e8Af
is where it ended. A report that moves its own starting point to fit a finding is
a report a lawyer cannot hand on.
"""

from __future__ import annotations

from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "app" / "services" / "reporting.py"


def test_narrative_does_not_say_the_trail_is_read_from_a_finding():
    body = SOURCE.read_text().split("def _reconstruction_narrative(", 1)[1]
    body = body.split("\n    def ", 1)[0]
    assert "so the trail is read from there" not in body
    assert "anchoring the trail at" not in body
    assert "The one finding names {primary}." in body
