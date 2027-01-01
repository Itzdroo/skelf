"""The documented TRON case: one published theft, reproduced and checkable.

TRON stays on the demo, so it needs what Ethereum has - one case with a
published outcome that the product reproduces, in the repo, runnable in one
click, and written up so a buyer can check it against the public record.

The case is the Kyrrex theft of 1 July 2024. The hot wallet TVjwYFzw... paid
7,925,454.140749 USDT to TLAD2m71..., which the published record names as the
attacker, in block 63,061,550, and the whole balance left that wallet again for
SunSwap's SmartExchangeRouter inside the same window.

TRON ranks no wallets. Nothing here may imply a ranking.
"""

from __future__ import annotations

import json
from pathlib import Path

from pdf_text import extract_text

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT / "app" / "data" / "sample_case_tron.json"
PDF = ROOT / "app" / "static" / "skelf-sample-case-file-tron.pdf"
APP_JS = ROOT / "app" / "static" / "app.js"
INDEX = ROOT / "app" / "static" / "index.html"
MAIN = ROOT / "app" / "main.py"
CORPUS = ROOT / "corpus" / "cases.json"

VICTIM = "TVjwYFzwVxL7VWhpHJYNBsF8Pv79eDsoqF"
ATTACKER = "TLAD2m71VqtEEz7uH7gwTSRqknK83JgdV6"
ROUTER = "TFVisXFaijZfeyeSjCEVkHfex7HGdTxzF9"
PUBLISHED_AMOUNT = 7_925_454.140749


def payload() -> dict:
    return json.loads(PAYLOAD.read_text())


def test_the_stored_payload_is_the_documented_case() -> None:
    metadata = payload()["metadata"]
    assert metadata["chain"] == "tron"
    assert metadata["target"] == VICTIM
    assert (metadata["from_block"], metadata["to_block"]) == (63061500, 63061700)


def test_the_trace_reaches_the_published_attacker_with_the_published_amount() -> None:
    body = payload()
    wallets = {node["id"]: node for node in body["nodes"] if node["kind"] != "transaction"}
    assert ATTACKER in wallets, "the published attacker wallet is not in the graph"
    assert ROUTER in wallets, "the wallet the balance was forwarded to is not in the graph"

    conservation = body["conservation"]
    assert conservation["token_symbol"] == "USDT"
    attacker = next(wallet for wallet in conservation["wallets"] if wallet["address"] == ATTACKER)
    assert round(attacker["inflow"], 6) == PUBLISHED_AMOUNT
    assert round(attacker["outflow"], 6) == PUBLISHED_AMOUNT, "the whole balance left the attacker"


def test_the_case_is_in_one_unit_and_names_it() -> None:
    metadata = payload()["metadata"]
    assert metadata["amount_unit_name"] == "USDT"
    assert "USDT" in (metadata["amount_unit_line"] or "")
    assert payload()["trail"]["token_symbol"] == "USDT"


def test_the_case_carries_no_ranking_and_says_why() -> None:
    body = payload()
    assert (body.get("ml_risk") or {}).get("ranking") == []
    note = (body.get("ml_risk") or {}).get("note") or ""
    assert "No wallet is ranked on TRON" in note


def test_the_demo_runs_it_in_one_click() -> None:
    page = INDEX.read_text()
    assert 'id="run-documented-tron-case"' in page
    js = APP_JS.read_text()
    tron = js.split("tron: {", 1)[1].split("},", 1)[0]
    assert VICTIM in tron
    assert "from_block: 63061500" in tron and "to_block: 63061700" in tron
    assert 'chain: "tron"' in tron
    assert 'runDocumentedCaseNamed("tron")' in js
    # The chain is set before the block range, because switching chain clears it.
    body = js.split("function runDocumentedCaseNamed", 1)[1].split("\n}", 1)[0]
    assert body.index("applyChainHints") < body.index("from.value")


def test_the_deployment_warms_it_at_boot() -> None:
    source = MAIN.read_text()
    assert VICTIM in source
    assert '"chain": "tron"' in source
    assert "for case in DOCUMENTED_CASES:" in source


def test_the_published_file_carries_the_case_and_no_ranking_claim() -> None:
    text = extract_text(PDF)
    squashed = "".join(text.split())
    assert VICTIM in squashed
    assert "63061500" in squashed and "63061700" in squashed
    assert ATTACKER in squashed
    assert "7,925,454" in squashed
    assert "".join("No wallet is ranked on TRON".split()) in squashed
    lowered = squashed.lower()
    for claim in ("rankedwallets", "topranked", "highestrisk"):
        assert claim not in lowered
    # "not a risk ranking" is the disclaimer, so the word itself is allowed.
    assert "notariskranking" in lowered or "noranking" in lowered


def test_the_corpus_entry_names_the_published_source_and_the_same_window() -> None:
    cases = {case["id"]: case for case in json.loads(CORPUS.read_text())["cases"]}
    case = cases["kyrrex-2024-07-01"]
    assert case["chain"] == "tron"
    assert case["start"] == VICTIM
    assert case["reached"] == [ATTACKER]
    assert (case["from_block"], case["to_block"]) == (63061500, 63061700)
    assert case["source"]["url"].startswith("https://github.com/tayvano/lazarus-bluenoroff-research")
    assert "TLAD2m71VqtEEz7uH7gwTSRqknK83JgdV6 - Direct Theft" in case["source"]["states"]


def test_the_methods_page_says_what_the_case_proves_and_does_not() -> None:
    page = (ROOT / "app" / "static" / "methods.html").read_text()
    squashed = " ".join(page.split())
    assert "The documented TRON case" in squashed
    assert "TRON cases are not ranked" in squashed
    assert "who controls either wallet" in squashed
