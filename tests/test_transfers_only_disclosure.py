"""A case has to say which question it did not ask.

Every wallet in a case is there because a transfer this trace read touched it.
A wallet that only signed a transaction - a relayer, an operator, an address that
approved a spend and moved nothing - is not in the case, and nothing on the page
said so. Silence there is not neutral: a reader who is told where the money went
takes the absence of a route as a finding about the chain, when it is a limit of
the read.

Two things are pinned:

* the disclosure is pushed from ``provenanceLines``, the one function that feeds
  the report card, the JSON export and the printed report, so it cannot reach one
  surface and miss another;
* it is unconditional, and it reads ``metadata.signer_read`` so that the day the
  signature read ships the sentence changes with it instead of going stale.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def _source() -> str:
    return APP_JS.read_text()


def test_the_case_says_it_was_read_from_transfers_only() -> None:
    source = _source()

    assert "This case was read from transfers only." in source, (
        "the transfers-only sentence is gone, so a case whose only way out was a "
        "signature reads as a case with nothing there"
    )
    assert "neither sent nor received a transfer of its own" in source, (
        "the sentence no longer names the wallet it leaves out, which is the part "
        "a reader can act on"
    )


def test_the_disclosure_is_pushed_through_the_shared_provenance_lines() -> None:
    source = _source()
    start = source.index("function provenanceLines(payload)")
    end = source.index("function ", start + 10)
    body = source[start:end]

    assert "This case was read from transfers only." in body, (
        "the sentence is no longer inside provenanceLines, so the printed report "
        "and the JSON export can drift from the page"
    )
    assert "lines.push(" in body
    assert "payload?.metadata?.signer_read" in body, (
        "the sentence no longer reads the signer_read flag, so the day the "
        "signature read ships it will still claim transfers only"
    )
