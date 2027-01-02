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
COLUMNS = {"rank": 54.0, "wallet": 76.0, "assets": 316.0, "transfers": 361.0, "hops": 416.0}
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


def test_a_wallet_named_twice_prints_once_and_says_so(tmp_path: Path) -> None:
    """Two casings of one address are one wallet, and the document says which."""

    payload = json.loads(PAYLOAD.read_text())
    rows = payload["report"]["ranked_dispersal_candidates"]
    duplicate = dict(rows[0])
    duplicate["address"] = rows[0]["address"].upper().replace("0X", "0x")
    duplicate["rank"] = len(rows) + 1
    payload["report"]["ranked_dispersal_candidates"] = rows + [duplicate]
    path = tmp_path / "duplicate.json"
    path.write_text(json.dumps(payload))

    try:
        out = subprocess.run(
            ["node", str(PROBE), str(RENDERER), str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    drawn = json.loads(out.stdout)

    addresses = [
        draw["text"].lower()
        for draw in drawn
        if draw["x"] == COLUMNS["wallet"] and draw["text"].startswith("0x")
    ]
    assert len(addresses) == len(set(addresses)), "the same wallet is printed twice"
    printed = "\n".join(draw["text"] for draw in drawn)
    assert "combined with another that named the same wallet" in printed


def test_a_tron_case_says_which_rows_count_the_coin_itself(tmp_path: Path) -> None:
    """The coin is read for the traced wallet only, and the column says so."""

    payload = json.loads((ROOT / "app" / "data" / "sample_case_tron.json").read_text())
    path = tmp_path / "tron.json"
    path.write_text(json.dumps(payload))
    try:
        out = subprocess.run(
            ["node", str(PROBE), str(RENDERER), str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    printed = " ".join(draw["text"] for draw in json.loads(out.stdout))
    assert "read for the traced wallet only" in printed


def test_a_merged_row_does_not_leave_a_gap_in_the_numbering(tmp_path: Path) -> None:
    """A numbered list that reads 1, 2, 4, 5 tells a reader a row went missing."""

    payload = json.loads(PAYLOAD.read_text())
    rows = payload["report"]["ranked_dispersal_candidates"]
    duplicate = dict(rows[2])
    duplicate["address"] = rows[2]["address"].upper().replace("0X", "0x")
    payload["report"]["ranked_dispersal_candidates"] = rows + [duplicate]
    path = tmp_path / "rank.json"
    path.write_text(json.dumps(payload))

    try:
        out = subprocess.run(
            ["node", str(PROBE), str(RENDERER), str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    drawn = json.loads(out.stdout)

    ranks = [
        draw["text"]
        for draw in drawn
        if draw["x"] == COLUMNS["rank"] and draw["text"].isdigit()
    ]
    assert ranks == [str(n) for n in range(1, len(rows) + 1)]


def test_the_action_counts_the_list_the_reader_is_given(tmp_path: Path) -> None:
    """The merge happens after the sentence was written, so the number is taken
    from the merged list."""

    payload = json.loads(PAYLOAD.read_text())
    rows = payload["report"]["ranked_dispersal_candidates"]
    duplicate = dict(rows[0])
    duplicate["address"] = rows[0]["address"].upper().replace("0X", "0x")
    payload["report"]["ranked_dispersal_candidates"] = rows + [duplicate]
    payload["report"]["recommended_actions"] = [
        f"{len(rows) + 1} dispersal candidates are listed nearest first, by hops from the traced wallet."
    ] + list(payload["report"]["recommended_actions"])
    path = tmp_path / "count.json"
    path.write_text(json.dumps(payload))

    try:
        out = subprocess.run(
            ["node", str(PROBE), str(RENDERER), str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        pytest.skip(f"this check needs node: {error}")
    printed = " ".join(draw["text"] for draw in json.loads(out.stdout))
    assert f"{len(rows)} dispersal candidates" in printed
    assert f"{len(rows) + 1} dispersal candidates" not in printed


def test_the_download_finishes_a_stored_total_with_its_window(tmp_path: Path) -> None:
    """The download was the fourth renderer, and the one that missed the window.

    On 52864d5 the page read "7 unique recipient addresses observed in the 5
    blocks read" while the PDF exported from the same payload read "7 unique
    recipient addresses observed." The page and the printed report derived it;
    this renderer printed the stored line verbatim. The samples did not catch it
    because they are regenerated server-side from fresh payloads, so they carry
    the server's sentence and prove only that the server writes it.
    """

    payload = json.loads(PAYLOAD.read_text())
    payload["coverage"]["blocks_read_for_tokens"] = 5
    payload["coverage"]["blocks_requested"] = 6
    payload["report"]["highlights"] = ["9 unique recipient addresses observed."] + list(
        payload["report"]["highlights"]
    )
    path = tmp_path / "stale-total.json"
    path.write_text(json.dumps(payload))

    out = subprocess.run(
        ["node", str(PROBE), str(RENDERER), str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    printed = "\n".join(draw["text"] for draw in json.loads(out.stdout))
    assert "9 unique recipient addresses observed." not in printed, (
        "the download printed a stored total with no window"
    )
    assert "9 unique recipient addresses observed in the 5 of 6 blocks read." in printed


def _draws(payload: dict, tmp_path: Path) -> list[dict]:
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(payload))
    out = subprocess.run(
        ["node", str(PROBE), str(RENDERER), str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout)


def test_a_42_character_address_leaves_every_value_under_its_own_header(tmp_path: Path) -> None:
    """Position, not text: a string check passes while the row is wrong.

    A 42-character address is the widest value in this table and the only one
    that varies - a checksummed address mixes wide capitals with narrow digits,
    so a character count said a row fitted while the drawn row did not. The
    wallet column was 190 wide once and an address overflowed it into the Assets
    value, which then sat under the Transfers header. This asserts where each
    value lands, and that the address is printed whole rather than truncated.
    """

    payload = json.loads(PAYLOAD.read_text())
    rows = payload["report"]["ranked_dispersal_candidates"]
    rows[0]["address"] = "0x" + "A1b2C3d4E5f6" * 3 + "aBcDeF12"
    rows[1]["address"] = "0x" + "1" * 40
    payload["report"]["ranked_dispersal_candidates"] = rows

    draws = _draws(payload, tmp_path)
    headers = {draw["text"]: draw["x"] for draw in draws if draw["text"] in ("#", "Wallet", "Assets", "Transfers", "Hops")}
    assert set(headers) == {"#", "Wallet", "Assets", "Transfers", "Hops"}

    header_y = max(headers_row["y"] for headers_row in draws if headers_row["text"] == "Wallet")
    edges = [
        (headers["#"], headers["Wallet"]),
        (headers["Wallet"], headers["Assets"]),
        (headers["Assets"], headers["Transfers"]),
        (headers["Transfers"], headers["Hops"]),
    ]
    # Only the triage rows: other tables and the prose in this document also
    # start at the wallet column's left edge, and a paragraph is meant to span
    # the page. A triage row is one with its number drawn under the # header.
    row_ys = {
        round(draw["y"], 2)
        for draw in draws
        if draw["y"] < header_y and abs(draw["x"] - headers["#"]) < 0.5 and draw["text"].isdigit()
    }
    assert row_ys, "no triage rows found"
    checked = 0
    for draw in draws:
        if round(draw["y"], 2) not in row_ys:
            continue
        for left, right in edges:
            if abs(draw["x"] - left) < 0.5:
                checked += 1
                assert draw["x"] + draw["width"] <= right + 0.5, (
                    f"{draw['text'][:24]!r} runs {draw['x'] + draw['width'] - right:.1f}pt past its column "
                    f"into the next one"
                )
    assert checked >= 8, "the value cells were not found"

    for address in (rows[0]["address"], rows[1]["address"]):
        printed = [draw["text"] for draw in draws if draw["text"].startswith(address[:12])]
        assert printed, f"{address} was not printed"
        assert all(text == address for text in printed), f"a 42-character address was truncated: {printed}"
