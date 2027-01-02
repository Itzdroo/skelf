"""The download prints what the payload's contents say, not what it stored.

A saved case is a snapshot of the build that made it. Three saved cases from
1 January carried a stored ordering sentence from before the order changed and
zeros in the two count fields that were added afterwards, and the download
printed both: the table header said nearest first while the actions block said
"listed in value order, largest transfer first", and every row read Assets 0,
Transfers 0 beside a detail line describing nine NFTs and a Blur Pool transfer.

The payload still holds everything needed to say it right - the features carry a
row per wallet and asset with its transfer count - so the document computes the
counts and the sentence at render time. These tests render the download's own
renderer, with a stand-in for pdf-lib, and assert on what it prints.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "tests" / "case_file_probe.js"
RENDERER = ROOT / "app" / "static" / "case-file.js"
PAYLOAD = ROOT / "app" / "data" / "sample_case.json"

# Where the candidate table puts each column, from the renderer's own layout.
COLUMNS = {"rank": 54.0, "wallet": 76.0, "assets": 266.0, "transfers": 311.0, "hops": 366.0}
COLUMN_ORDER = ["rank", "wallet", "assets", "transfers", "hops"]

OLD_ACTION = (
    "5 dispersal candidates are listed in value order, largest transfer first. "
    "Read the risk ranking first: value order and risk order answer different questions."
)
OLD_HIGHLIGHT = (
    'The first asset out left the traced wallet to 0x02EfC390c8c60e978e991B15D71EBAA34783f090 at block 16905894 (1 BSIDE). It is one unit of a non-fungible token, not a sum of money. The value list below is in value order, with hops counted from the traced wallet, so it is not the same list as the risk ranking, which is the one that says which wallet to read first.'
)


def stale_payload(tmp_path: Path) -> Path:
    """The documented case as an old build would have saved it."""

    payload = json.loads(PAYLOAD.read_text())
    for row in payload["report"]["ranked_dispersal_candidates"]:
        row["asset_count"] = 0
        row["transfer_count"] = 0
    payload["report"]["recommended_actions"] = [OLD_ACTION] + list(payload["report"]["recommended_actions"])
    payload["report"]["highlights"] = [OLD_HIGHLIGHT] + list(payload["report"]["highlights"])
    path = tmp_path / "stale.json"
    path.write_text(json.dumps(payload))
    return path


@pytest.fixture(scope="module")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> list[dict]:
    workdir = tmp_path_factory.mktemp("download")
    payload = stale_payload(workdir)
    try:
        out = subprocess.run(
            ["node", str(PROBE), str(RENDERER), str(payload)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    except subprocess.CalledProcessError as error:
        pytest.fail(f"the download renderer threw: {error.stderr[-800:]}")
    return json.loads(out.stdout)


def test_no_ordering_claim_other_than_the_current_one_is_printed(rendered) -> None:
    printed = "\n".join(draw["text"] for draw in rendered)
    assert "value order" not in printed.lower()
    assert "nearest first" in printed.lower()


def test_every_row_prints_the_counts_its_own_detail_line_describes(rendered) -> None:
    payload = json.loads(PAYLOAD.read_text())
    counted: dict[str, tuple[int, int]] = {}
    for feature in payload.get("wallet_features") or []:
        key = str(feature.get("address", "")).lower()
        if not key:
            continue
        assets, transfers = counted.get(key, (set(), 0))
        assets.add(feature.get("contract_address") or feature.get("token_symbol"))
        counted[key] = (assets, transfers + int(feature.get("event_count") or 0))

    for candidate in payload["report"]["ranked_dispersal_candidates"]:
        address = candidate["address"]
        row_y = next(
            (draw["y"] for draw in rendered if draw["x"] == COLUMNS["wallet"] and draw["text"].startswith(address[:12])),
            None,
        )
        assert row_y is not None, f"{address} is not printed"
        assets, transfers = counted[address.lower()]
        at_row = {draw["x"]: draw["text"] for draw in rendered if draw["y"] == row_y}
        assert at_row[COLUMNS["assets"]] == str(len(assets)), f"{address} assets"
        assert at_row[COLUMNS["transfers"]] == str(transfers), f"{address} transfers"


def test_no_cell_reaches_into_the_column_beside_it(rendered) -> None:
    starts = [COLUMNS[name] for name in COLUMN_ORDER]
    # Only the table: a section heading sits at the same left margin as the rank
    # column, and a paragraph is wrapped to the page width on purpose.
    header_y = max(draw["y"] for draw in rendered if draw["text"] == "Transfers")
    last_row_y = min(draw["y"] for draw in rendered if draw["x"] == COLUMNS["wallet"] and " " not in draw["text"])
    for draw in rendered:
        if draw["x"] not in starts:
            continue
        if not (last_row_y <= draw["y"] <= header_y):
            continue
        if " " in draw["text"]:
            continue
        index = starts.index(draw["x"])
        if index + 1 == len(starts):
            continue
        limit = starts[index + 1]
        assert draw["x"] + draw["width"] <= limit, f"{draw['text']!r} overflows into the next column"
