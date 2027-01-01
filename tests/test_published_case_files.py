"""Every case file the site publishes, held to the build that generated it.

The sample file had a guard of its own and the other case studies had none, so a
copy change could leave the Euler file saying "the suspicious root wallet" seven
hours after the pipeline stopped using the word, and nothing failed. A published
case file is the document a prospect reads before deciding whether the tool is
honest, so each one gets the same checks:

* no sentence the current build no longer writes,
* no promise the product does not keep,
* for the files whose payload is stored, the plain summary is the one the code
  writes today for that case,
* a non-fungible exit hop is called an asset, not funds.

The last test makes the set itself the guard: a case file added to the site
without an entry here fails, so the next one cannot ship unchecked.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from pdf_text import extract_text
from test_sample_case_file import squash, summary_the_build_writes_today

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class PublishedCase:
    name: str
    pdf: Path
    payload: Path | None


CASES = (
    PublishedCase(
        "sample",
        ROOT / "app" / "static" / "skelf-sample-case-file.pdf",
        ROOT / "app" / "data" / "sample_case.json",
    ),
    PublishedCase(
        "euler",
        ROOT / "site" / "assets" / "euler-case-file-2026-12.pdf",
        ROOT / "docs" / "case-files" / "euler-case-2026-12.json",
    ),
    PublishedCase(
        "euler-v5",
        ROOT / "site" / "assets" / "euler-case-file-2026-12-v5.pdf",
        ROOT / "docs" / "case-files" / "euler-case-2026-12.json",
    ),
    PublishedCase(
        "tron-sample",
        ROOT / "app" / "static" / "skelf-sample-case-file-tron.pdf",
        ROOT / "app" / "data" / "sample_case_tron.json",
    ),
    PublishedCase(
        "swerve",
        ROOT / "site" / "assets" / "swerve-case-file-2026-12.pdf",
        None,
    ),
    PublishedCase(
        "swerve-v2",
        ROOT / "site" / "assets" / "swerve-case-file-2026-12-v2.pdf",
        None,
    ),
)

IDS = [case.name for case in CASES]

# Sentences the build used to write and does not write now. Each one shipped in a
# published file after the app had stopped saying it.
RETIRED = {
    "suspiciousrootwallet": "the traced wallet is no longer called suspicious",
    "wewillsendyouone": "the report no longer promises to send a freeze letter",
    "giveusacasewithaconfirmedexchangetouchpoint": "the offer sentence was retired",
    "fromthetracedwalletfromblock": "the window is joined with a comma, not a second 'from'",
}


@pytest.fixture(scope="module")
def texts() -> dict[str, str]:
    out = {}
    for case in CASES:
        assert case.pdf.exists(), f"the {case.name} case file is missing from the bundle"
        out[case.name] = squash(extract_text(case.pdf))
    return out


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_the_published_file_carries_no_retired_sentence(case: PublishedCase, texts: dict[str, str]) -> None:
    text = texts[case.name].lower()
    for phrase, why in RETIRED.items():
        assert phrase not in text, (
            f"the {case.name} case file still carries a sentence the build retired: {why}. "
            "Regenerate it from the deployed build (scripts/build_sample_case_file.py)"
        )


@pytest.mark.parametrize("case", [c for c in CASES if c.payload], ids=[c.name for c in CASES if c.payload])
def test_the_stored_payload_is_the_case_the_build_describes_today(
    case: PublishedCase, texts: dict[str, str]
) -> None:
    """A stored capture drifts when the copy changes, so it is compared to the code.

    This is the check that would have caught the Euler file: the PDF and the
    payload agreed with each other and both predated the fix.
    """

    assert case.payload is not None
    payload = json.loads(case.payload.read_text())
    stored = payload["report"].get("plain_summary") or ""
    expected = summary_the_build_writes_today(payload) or ""
    assert stored.strip(), f"the {case.name} payload has no plain summary"
    assert squash(stored) == squash(expected), (
        f"the {case.name} payload was captured before a copy change; capture the case again "
        "and regenerate the file"
    )
    assert squash(expected) in texts[case.name], (
        f"the {case.name} case file does not carry the plain summary the build writes"
    )


@pytest.mark.parametrize("case", [c for c in CASES if c.payload], ids=[c.name for c in CASES if c.payload])
def test_a_non_fungible_exit_hop_is_called_an_asset(case: PublishedCase, texts: dict[str, str]) -> None:
    """A token that is not money must not be printed as money leaving the wallet."""

    assert case.payload is not None
    payload = json.loads(case.payload.read_text())
    hop = ((payload.get("ml_risk") or {}).get("exit_hop")) or {}
    if str(hop.get("asset_standard") or "").upper() not in {"ERC721", "TRC721"}:
        pytest.skip(f"the {case.name} exit hop is not a non-fungible token")
    text = texts[case.name].lower()
    assert "fundsfirstleftthetracedwallet" not in text, (
        f"the {case.name} exit hop is non-fungible, so the first highlight must call it an asset"
    )
    assert "thefirstassetout" in text


def family_of(path: Path) -> str:
    """The document a filename belongs to, with its revision suffix removed."""

    import re

    return re.sub(r"-v\d+(?=\.pdf$)", "", path.name)


def test_every_published_case_file_is_covered_here() -> None:
    """The set is the guard: a new file on the site without an entry fails.

    Revisions are not separate documents. An older name stays on disk so a pinned
    link keeps working, and it carries the same bytes as the guarded file, so the
    guard is per document and the byte check below holds each name to it.
    """

    covered = {family_of(case.pdf) for case in CASES}
    covered.add("skelf-sample-case-file")
    published = sorted((ROOT / "site" / "assets").glob("*.pdf"))
    published += sorted((ROOT / "app" / "static").glob("skelf-sample-case-file*.pdf"))
    uncovered = [path.name for path in published if family_of(path) not in covered]
    assert not uncovered, (
        "these published case files have no drift guard: "
        + ", ".join(uncovered)
        + " - add each one to CASES in tests/test_published_case_files.py"
    )


def test_every_revision_of_a_case_file_carries_the_same_bytes() -> None:
    """A corrected document is published under a new name, not only over the old.

    The assets are served immutable for a year, so a name that was cached keeps
    serving what it held: the fix reaches the new name, and the old name is
    refreshed for anyone who reaches it without a cached copy. Both names carry
    the current document, so neither can quietly stay wrong.
    """

    guarded: dict[str, Path] = {}
    for case in CASES:
        guarded.setdefault(family_of(case.pdf), case.pdf)
    published = sorted((ROOT / "site" / "assets").glob("*.pdf"))
    for path in published:
        reference = guarded.get(family_of(path))
        if reference is None:
            continue
        assert path.read_bytes() == reference.read_bytes(), (
            f"{path.name} and {reference.name} are the same document and must carry the same bytes"
        )


def test_the_site_links_every_case_file_it_publishes() -> None:
    """An asset nothing links is a link a prospect cannot open.

    Older revisions stay on disk so a pinned link keeps working, so the check is
    per document rather than per filename: at least one revision of each case
    study has to be reachable from the page.
    """

    import re

    page = (ROOT / "site" / "index.html").read_text()
    families: dict[str, list[str]] = {}
    for case in CASES:
        if case.pdf.parent.name != "assets":
            continue
        family = re.sub(r"-v\d+(?=\.pdf$)", "", case.pdf.name)
        families.setdefault(family, []).append(case.pdf.name)
    for family, names in families.items():
        assert any(name in page for name in names), f"site/index.html links no revision of {family}"
        # The page points at the newest revision: an older name may be served from
        # a cache that predates the correction.
        newest = max(names, key=lambda name: int(re.search(r"-v(\d+)\.pdf$", name).group(1)) if re.search(r"-v(\d+)\.pdf$", name) else 1)
        assert newest in page, f"site/index.html still points at an older revision of {family}"


def test_the_site_quotes_the_window_the_euler_file_covers() -> None:
    """A number printed twice on one page is the same drift problem as a sentence.

    The proof panel said 100 blocks and the case-study card below it said 110, on
    the same screen. Both now come from the payload the file was built from, so a
    new capture with a different window fails here until the page follows it.
    """

    import re

    payload = json.loads((ROOT / "docs" / "case-files" / "euler-case-2026-12.json").read_text())
    metadata = payload["metadata"]
    span = metadata["to_block"] - metadata["from_block"] + 1
    page = (ROOT / "site" / "index.html").read_text()

    claims = {int(count) for count in re.findall(r"(\d+)-block window", page)}
    assert claims == {span}, (
        f"the page quotes {sorted(claims)} blocks for a window the file covers in {span}; "
        "every block count on the page has to be the one the published file was built from"
    )
    assert f'>{span}</span><span class="proof-l">blocks of the Euler exploit window' in page, (
        "the proof panel no longer states the block count the file covers"
    )
    assert f'<span class="mono">{metadata["from_block"]}</span>' in page, (
        "the page does not quote the window the Euler file starts at"
    )
    assert f'<span class="mono">{metadata["to_block"]}</span>' in page
    assert "16817993" not in page, (
        "the page still quotes the 110-block window the tool cannot read in one trace"
    )


@pytest.mark.parametrize("case", [c for c in CASES if c.payload], ids=[c.name for c in CASES if c.payload])
def test_the_document_says_where_a_freeze_request_can_go(case: PublishedCase, texts: dict[str, str]) -> None:
    """The exported file is the copy a buyer keeps, so the fact lives in it.

    The page states it in the freeze block and the action list carries only the
    offer; when the sentence was removed from the action the document offered a
    letter without ever saying there was nowhere to send one.
    """

    assert case.payload is not None
    payload = json.loads(case.payload.read_text())
    exchanges = [
        role
        for role in payload["report"].get("protocol_roles") or []
        if str(role.get("role") or "") == "exchange_candidate"
    ]
    text = texts[case.name]
    if exchanges:
        assert squash("freeze request can be addressed to") in text, (
            f"the {case.name} document names exchange touchpoints but never says a freeze request can go to them"
        )
    else:
        assert squash("so a freeze request has nowhere to go") in text, (
            f"the {case.name} document has no exchange touchpoint and never says so"
        )
