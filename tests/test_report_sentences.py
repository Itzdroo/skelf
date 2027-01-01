"""Every sentence the report prints, held to the payload it is printed on.

Three false sentences shipped in one afternoon and the suite never saw any of
them, because the sentences were built inline in a file with no way to hand them
a payload. The builders now live in app/static/copy.js with no DOM in reach, and
these tests run them under node against fixtures.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

COPY = Path(__file__).resolve().parents[1] / "app" / "static" / "copy.js"

NODE = shutil.which("node")


def say(function: str, payload: dict) -> str:
    if NODE is None:  # pragma: no cover - node is present in the workspace box
        pytest.skip("node is not available to run the copy module")
    script = (
        f"const copy = require({json.dumps(str(COPY))});"
        f"process.stdout.write(copy.{function}({json.dumps(payload)}));"
    )
    result = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def say_export(payload: dict) -> list:
    if NODE is None:  # pragma: no cover
        pytest.skip("node is not available to run the copy module")
    script = (
        f"const copy = require({json.dumps(str(COPY))});"
        f"process.stdout.write(JSON.stringify(copy.exportContradictions({json.dumps(payload)})));"
    )
    result = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_a_wallet_that_sent_none_of_the_token_is_not_described_as_filtering_it() -> None:
    # The published defect: the sentence read the dust threshold and never
    # checked that anything had been filtered, so a wallet that sent no Blur Pool
    # was described as having sent some below the line.
    sentence = say(
        "trailSentence",
        {
            "hops": 0,
            "rootOutflow": 0.0,
            "attributedValue": 0.0,
            "transfersRead": 12,
            "dustThreshold": 0.0,
            "followed": "Blur Pool",
            "named": True,
            "tokenSymbol": "Blur Pool",
        },
    )

    assert "no Blur Pool transfer left the traced wallet" in sentence
    assert "dust" not in sentence.lower()
    assert "threshold" not in sentence.lower()


def test_a_dust_line_names_the_largest_amount_it_called_dust() -> None:
    sentence = say(
        "trailSentence",
        {
            "hops": 0,
            "rootOutflow": 500.0,
            "attributedValue": 0.0,
            "transfersRead": 12,
            "dustThreshold": 37_206.68,
            "followed": "USDT",
            "named": True,
            "tokenSymbol": "USDT",
        },
    )

    assert "the largest amount it called dust was 37,206.68" in sentence
    assert "threshold" not in sentence.lower()


def test_nothing_read_says_there_was_nothing_to_follow() -> None:
    sentence = say(
        "trailSentence",
        {"hops": 0, "rootOutflow": 0, "attributedValue": 0, "transfersRead": 0, "dustThreshold": 0},
    )

    assert "no transfer was read in this window" in sentence


def test_a_multi_asset_case_does_not_imply_a_total() -> None:
    sentence = say(
        "multiAssetSentence",
        {
            "valueRead": [
                {"token_symbol": "SHIB", "amount": 5.4e12, "transfer_count": 1},
                {"token_symbol": "PEPE", "amount": 1.9e12, "transfer_count": 1},
                {"token_symbol": "USDT", "amount": 12_697_481.77, "transfer_count": 6},
            ],
            "stablecoins": ["USDT", "USDC", "DAI"],
        },
    )

    assert "3 distinct assets" in sentence
    assert "no price source" in sentence
    assert "6 transfers totalling 12,697,481.77" in sentence
    # It must not add the assets together and call it a value.
    assert "7.3" not in sentence


def test_the_save_promise_is_the_same_true_sentence_on_both_deployments() -> None:
    """The demo used to tell the reader a deploy could wipe their saved case.

    That was untrue - the store is Postgres and a saved case has outlived ten
    builds - and it sat beside the button that keeps the case, arguing against
    pressing it. A test that asserted the sentence protected the claim rather
    than the reader, so it now asserts the promise is true and the same.
    """

    demo = say("savePromise", {"publicDemo": True})
    real = say("savePromise", {"publicDemo": False})

    assert "wipe" not in demo and "wipe" not in real
    assert "until you delete it" in demo and "until you delete it" in real
    assert "only you can read it" in demo and "only you can read it" in real
    assert demo == real


def test_the_unread_standard_is_stated() -> None:
    sentence = say("statedLimits", {})

    assert "ERC-1155" in sentence
    assert "not read" in sentence


def test_the_export_refuses_to_contradict_its_payload() -> None:
    # The defect that lived longest: a placeholder token name printed in 36 places
    # in the one artifact that leaves the building.
    problems = say_export(
        {
            "metadata": {"amount_unit_name": None, "to_block": 5, "requested_to_block": 5},
            "value_read": [{"token_symbol": "USDT", "amount": 1, "transfer_count": 1}],
        }
    )
    assert any("names no unit" in line for line in problems)


def test_a_cut_window_must_be_stated_in_the_document() -> None:
    problems = say_export(
        {
            "metadata": {"amount_unit_name": "USDT", "to_block": 100, "requested_to_block": 368, "warnings": []},
            "value_read": [{"token_symbol": "USDT", "amount": 1, "transfer_count": 1}],
        }
    )
    assert any("were requested and not read" in line for line in problems)


def test_a_consistent_payload_exports_clean() -> None:
    problems = say_export(
        {
            "metadata": {
                "amount_unit_name": "TRX",
                "to_block": 68994720,
                "requested_to_block": 68994720,
                "exclusions": {"zero_amount": 2},
                "excluded_transfers": [{"reason": "zero_amount"}, {"reason": "zero_amount"}],
                "graph_excluded_note": "Left out: 2 transfers of zero.",
                "warnings": [],
            },
            "value_read": [{"token_symbol": "TRX", "amount": 1, "transfer_count": 1}],
        }
    )
    assert problems == []


def test_a_tied_ranking_says_the_order_is_a_tie_break() -> None:
    if NODE is None:  # pragma: no cover
        pytest.skip("node is not available to run the copy module")
    script = (
        f"const copy = require({json.dumps(str(COPY))});"
        "process.stdout.write(JSON.stringify(copy.tiedRanks(["
        "{score: 0.9991991913}, {score: 0.9991991913}, {score: 0.9989506786}, {score: 0.995452583}])));"
    )
    result = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    tied = json.loads(result.stdout)
    assert tied["groups"] == [[1, 2]]
    assert "indistinguishable" in tied["sentence"]
    assert "tie-break" in tied["sentence"]


def test_a_trail_total_larger_than_the_root_outflow_says_what_it_counts() -> None:
    # Kyrrex: 15,910,272.28 on the trail against 7,972,636.14 out of the wallet,
    # because the trail counts the value again at every hop.
    sentence = say("trailTotalSentence", {"valueOnTrail": 15_910_272.281498, "rootOutflow": 7_972_636.140749})

    assert "15,910,272.28" in sentence
    assert "7,972,636.14" in sentence
    assert "not the size of the loss" in sentence
    assert say("trailTotalSentence", {"valueOnTrail": 5, "rootOutflow": 9}) == ""


def test_the_graph_says_it_draws_what_the_trail_left_out() -> None:
    sentence = say("graphDustNote", {"dustCount": 2, "tokenSymbol": "TRX"})

    assert "2 the trail treated as dust" in sentence
    assert "did not follow" in sentence
    assert "The trail follows TRX" in sentence
    # Nothing to declare when nothing was dust.
    assert say("graphDustNote", {"dustCount": 0, "tokenSymbol": "TRX"}) == ""
