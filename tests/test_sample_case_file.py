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

from app.services.caveat import SHIPPED_CAVEAT
pytest.importorskip("skelf_ml", reason="the private ranking package is not installed")
from skelf_ml import MODEL_PATH

from pdf_text import extract_pages, extract_text

ROOT = Path(__file__).resolve().parents[1]
PDF = ROOT / "app" / "static" / "skelf-sample-case-file.pdf"
APP_JS = ROOT / "app" / "static" / "app.js"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"
ARTIFACT = MODEL_PATH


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
    # The rows say "ranked higher" now, so the caveat says "the higher band": one
    # fact, one set of words. The figure itself is unchanged.
    share = re.search(r"(\d+\.\d+)% land in the higher band", shipped_sentence())
    assert share, "the shipped sentence no longer states the false-positive share"
    assert squash(f"{share.group(1)}% land in the higher band") in squash(served_text)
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


def _as_objects(value: object) -> object:
    """The stored JSON read the way the pipeline passes it to the summary builder.

    The payload is JSON; the code takes attribute objects. Turning one into the
    other here lets the test call the shipped function over the stored case,
    instead of trusting that the stored paragraph still matches the code.
    """

    from types import SimpleNamespace

    if isinstance(value, dict):
        return SimpleNamespace(**{key: _as_objects(item) for key, item in value.items()})
    if isinstance(value, list):
        return [_as_objects(item) for item in value]
    return value


def summary_the_build_writes_today(payload: dict) -> str | None:
    """What the shipped code says about the stored case, computed now.

    This is the check that was missing. The old test compared the payload to the
    PDF, which passed happily while both were stale: the payload was captured
    before the non-fungible-token fix and the file printed "Money left the wallet
    - 1.00 BSIDE" over an ERC-721 transfer long after the build had stopped
    saying that. Comparing the payload to the code catches a capture that
    predates a copy change, which is the failure a prospect would see.
    """

    from app.services.plain_summary import build_plain_summary

    trail = _as_objects(payload["trail"])
    risk = payload.get("ml_risk") or {}
    exit_hop = _as_objects(risk["exit_hop"]) if risk.get("exit_hop") else None
    exit_hop_held = bool(exit_hop) and any(
        str(node.get("id", "")).lower() == str(exit_hop.address).lower()
        and float(node.get("total_out") or 0.0) == 0.0
        for node in payload.get("nodes") or []
    )
    roles = payload["report"].get("protocol_roles") or []
    return build_plain_summary(
        exit_hop=exit_hop,
        trail=trail,
        has_events=bool(payload["metadata"].get("decoded_event_count")),
        protocol_addresses=frozenset(
            role["address"]
            for role in roles
            if role.get("role") in {"swap_router_candidate", "liquidity_pool_candidate"}
        ),
        token_symbol=payload["trail"].get("token_symbol"),
        exit_hop_held=exit_hop_held,
    )


def test_the_stored_payload_says_what_the_build_says_today() -> None:
    payload = json.loads(PAYLOAD.read_text())
    stored = payload["report"]["plain_summary"]
    expected = summary_the_build_writes_today(payload)
    assert stored.strip(), "the stored payload has no plain summary to render"
    assert squash(stored) == squash(expected or ""), (
        "the stored payload's plain summary is not the one the shipped code writes for this "
        "case, so it was captured before a copy change; capture the case again and regenerate "
        "the file with scripts/build_sample_case_file.py"
    )


def test_the_served_file_carries_that_summary(served_text: str) -> None:
    payload = json.loads(PAYLOAD.read_text())
    summary = summary_the_build_writes_today(payload) or ""
    assert summary.strip(), "the build writes no plain summary for the stored case"
    assert squash(summary) in squash(served_text), (
        "the served sample case file does not carry the plain summary the build writes; "
        "regenerate it with scripts/build_sample_case_file.py"
    )


def test_the_served_file_opens_with_that_summary() -> None:
    """The paragraph a complainant reads first has to be on page one, above the
    ranking. A file that carries it on page three has hidden it."""

    payload = json.loads(PAYLOAD.read_text())
    summary = summary_the_build_writes_today(payload) or ""
    pages = extract_pages(PDF)
    assert pages, "the served sample case file has no readable pages"
    assert squash(summary) in squash(pages[0]), (
        "the served sample case file does not open with the plain summary; "
        "regenerate it with scripts/build_sample_case_file.py"
    )


def test_every_row_that_was_read_through_a_fallback_says_so(served_text: str) -> None:
    """A row whose history came from a second provider prints the marker, because
    the file said "history from alchemy:eth" on rows the app had already corrected
    to "fallback from blockscout:eth". One marker per such row, counted, so a
    file that lost them cannot pass on a single stray mention."""

    ranking = (json.loads(PAYLOAD.read_text()).get("ml_risk") or {}).get("ranking") or []
    fallbacks = [row for row in ranking if row.get("history_fallback_from")]
    if not fallbacks:
        pytest.skip("the stored payload has no fallback rows")
    squashed = squash(served_text)
    assert squashed.count("fallback") >= len(fallbacks), (
        "the served sample case file is missing fallback markers the stored payload holds; "
        "regenerate it with scripts/build_sample_case_file.py"
    )
    for provider in {row["history_fallback_from"] for row in fallbacks}:
        assert squash(provider) in squashed, f"the file never names {provider}"


def test_a_small_transfer_still_gets_a_visible_line() -> None:
    """A wallet whose only edge was a small amount read as a node floating with
    nothing attached, because the line under it was 0.7px at 13% opacity. The
    drawing keeps a floor so a thin edge is thin, not invisible."""

    script = APP_JS.read_text()
    assert ".range([1.2, 6])" in script, "the line width scale lost its visible floor"
    assert ".range([0.38, 0.85])" in script, "the line opacity scale lost its visible floor"
    assert "the thinnest line is still drawn" in script


def test_the_node_link_view_puts_the_money_on_the_canvas() -> None:
    """The default view drew roles and scores and no money, so the first question
    a complainant asks was answered only on hover. The largest transfers carry
    their amount as a label; the drawing keeps the rest on hover."""

    script = APP_JS.read_text()
    assert "function edgeAmountText(" in script
    assert "function labelledEdges(" in script
    assert 'attr("class", "graph-edge-amount")' in script
    assert "graph-edge-amount" in (ROOT / "app" / "static" / "styles.css").read_text()


def test_the_ranking_column_says_the_contributions_are_log_odds(served_text: str) -> None:
    """The numbers in that column are log-odds, not counts.

    The column read "Why it ranked" and printed "+20.00" beside a Transfers
    column, so a reader took twenty for the wallet's counterparty count when it
    had about 1,470. The header and the footnote both state the unit now, and a
    stale file that still prints the old column fails here.
    """

    squashed = squash(served_text).lower()
    assert "whatmovedthescore(log-odds)" in squashed
    assert "log-odds,notacountoranamount" in squashed


def test_every_published_sample_link_serves_the_same_document() -> None:
    """A pinned link keeps working, and it keeps working correctly.

    Each revision is published under a new name because the assets are served
    immutable, and the older names carry the current bytes: a document that was
    wrong once should not stay wrong for whoever holds the old link.
    """

    current = ROOT / "app" / "static" / "skelf-sample-case-file-v5.pdf"
    for name in (
        "skelf-sample-case-file.pdf",
        "skelf-sample-case-file-v2.pdf",
        "skelf-sample-case-file-v3.pdf",
        "skelf-sample-case-file-v4.pdf",
        "skelf-sample-case-file-v5.pdf",
    ):
        assert (ROOT / "app" / "static" / name).read_bytes() == current.read_bytes(), name
    page = (ROOT / "app" / "static" / "index.html").read_text()
    assert "/static/skelf-sample-case-file-v5.pdf" in page


def test_the_sample_payload_is_a_defaulted_run() -> None:
    """The front page's sample is what a stranger gets, not a labelled profile.

    The document is the one people read to decide whether the tool is honest, so
    it has to be the output of the default run: a neutral title, and the neutral
    summary rather than the incident-response sales line.
    """

    payload = json.loads(PAYLOAD.read_text())
    assert payload["report"]["title"] == "Wallet trace"
    assert "Rapidly reconstruct" not in payload["report"]["summary"]
    assert payload["metadata"].get("analysis_profile") == "incident_response"
    assert not payload.get("metadata", {}).get("profile_chosen")


def test_the_published_pdf_does_not_carry_a_sentence_the_app_no_longer_says() -> None:
    """The sample file is a copy of the build, and it drifted a day behind it.

    The app stopped calling the victim's wallet suspicious and stopped calling a
    non-fungible transfer funds; the published PDF still said both, because it is
    printed from a stored capture. A stranger reads that document first, so it
    gets the same guard the pricing pages have: text the current pipeline would
    no longer generate fails the suite here.
    """

    text = squash(extract_text(PDF)).lower()

    assert "suspiciousrootwallet" not in text, (
        "the published case file still calls the traced wallet suspicious, which the exploit narrative no longer does"
    )
    payload = json.loads(PAYLOAD.read_text())
    hop = ((payload.get("ml_risk") or {}).get("exit_hop")) or {}
    if str(hop.get("asset_standard") or "").upper() in {"ERC721", "TRC721"}:
        assert "fundsfirstleftthetracedwallet" not in text, (
            "the exit hop is a non-fungible token, so the first highlight must call it an asset, not funds"
        )
        assert "thefirstassetout" in text


def test_the_committed_file_is_what_the_build_renders_today(tmp_path) -> None:
    """Render the document again and compare its text with the committed one.

    The old checks read the PDF and looked for a handful of strings, so a file
    built before a copy change passed as long as it still carried the caveat - it
    reported green over six sentences the payload had stopped saying. Chrome
    stamps a creation time and a document id, so bytes will never match; the text
    will, and the text is where every copy change lands.
    """

    import subprocess
    import sys

    fresh = tmp_path / "fresh.pdf"
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_sample_case_file.py"), "--out", str(fresh)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"the build could not render the document: {result.stderr[-800:]}"
    def without_the_clock(text: str) -> str:
        # The masthead prints the moment of printing, so two renders seconds apart
        # differ by design. Everything else in the document is the build's own
        # text, and that is what has to match.
        return re.sub(r"\d{2}\s*[A-Z]{3}\s*\d{4}\s*,?\s*\d{2}:\d{2}", "", squash(text))

    assert without_the_clock(extract_text(fresh)) == without_the_clock(extract_text(PDF)), (
        "the committed sample case file is not what this build renders from the stored payload; "
        "regenerate it with scripts/build_sample_case_file.py"
    )


def test_the_file_does_not_claim_the_model_separated_tied_rows(served_text: str) -> None:
    """The sentence that credited the model with a tie-break it never makes."""

    assert squash("separated by the model's own order") not in squash(served_text)
    ranking = (json.loads(PAYLOAD.read_text()).get("ml_risk") or {}).get("ranking") or []
    scores = [round(float(row.get("score") or 0.0), 4) for row in ranking]
    if len(scores) != len(set(scores)):
        assert squash("shown in a fixed order that is not the model's ranking") in squash(served_text)


def test_the_file_carries_every_rule_and_warning_the_payload_holds(served_text: str) -> None:
    """A document that drops the rules or the warnings is not the case."""

    payload = json.loads(PAYLOAD.read_text())
    flat = squash(served_text)
    for outcome in payload.get("rule_outcomes") or []:
        # The table prints the note when there is one and the declined_by line
        # when there is not, so the test asks for the line the document actually
        # shows rather than for both.
        line = str(outcome.get("note") or outcome.get("declined_by") or "").strip()
        if len(line) > 20:
            assert squash(line) in flat, f"the document is missing the rule line: {line[:60]}"
    for warning in (payload.get("metadata") or {}).get("warnings") or []:
        text = str(warning).strip()
        if len(text) > 20:
            assert squash(text) in flat, f"the document is missing the warning: {text[:60]}"


def test_the_file_says_which_build_made_it(served_text: str) -> None:
    """Staleness has to be provable from the document, not inferred from it.

    The masthead prints the seven-character form. It printed the whole 40-character
    sha before, which wrapped onto a second line on this document while the TRON
    one - stamped with a short id - fitted, so two files from the same build did
    not look like the same document. The stamp still resolves to a commit;
    tests/test_sample_build_stamp_resolves.py holds the payload to that.
    """

    payload = json.loads(PAYLOAD.read_text())
    build = str((payload.get("metadata") or {}).get("build") or "unknown")
    printed = build[:7] if len(build) >= 7 else build
    assert squash(f"build {printed}").lower() in squash(served_text).lower(), (
        "the document does not print the build that produced it; a stale file cannot be told from a fresh one"
    )


def test_no_section_is_printed_twice(served_text: str) -> None:
    """A section that appears twice is a defect no string check would catch.

    The freshness test compares the committed file to a fresh render, which
    catches a stale file but not a block printed twice: both copies carry the
    duplicate. The Warnings section was emitted twice for exactly that reason, so
    the headings are counted here rather than looked for.
    """

    # A heading is a line of its own, printed in upper case. Counting the word
    # anywhere caught prose ("rule findings") and reported three sections where
    # there was one.
    for name in ("Warnings", "Findings", "Protocol roles", "Key metrics", "Recommended actions"):
        pattern = rf"^\s*{re.escape(name.upper())}\s*$"
        seen = len(re.findall(pattern, served_text, re.MULTILINE | re.IGNORECASE))
        assert seen <= 1, f"{name} appears {seen} times as a heading in the document"
