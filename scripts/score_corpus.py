"""Score the tracer against the labelled case corpus.

Every case names the address a complaint would start from, the window, the
wallets the money is known to have reached, and the published source for that.
This runs the tracer from the start address and reports which of those wallets it
found on its own, so a change to the tracer is measured against cases it was not
built around.

    python scripts/score_corpus.py --corpus corpus/cases.json
    python scripts/score_corpus.py --corpus corpus/cases.json --value-following on
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load(path: Path) -> list[dict]:
    data = json.loads(path.read_text())
    cases = data.get("cases") or []
    for case in cases:
        for field in ("id", "chain", "start", "from_block", "to_block", "reached", "source"):
            if field not in case:
                raise SystemExit(f"{case.get('id', '<unnamed>')} is missing {field}")
        if not case["reached"]:
            raise SystemExit(f"{case['id']} has no labelled wallet, so it scores nothing")
        if not case["source"].get("url"):
            raise SystemExit(f"{case['id']} has no source URL; a label without a source is an assumption")
    return cases


def _run(case: dict, value_following: bool):
    from app.core.config import Settings
    from app.models.schemas import AnalyzeRequest
    from app.services.pipeline import AnalysisBudget, FlowAnalyzer

    settings = Settings.from_env()
    settings.cache_enabled = False
    # The switch only exists on the branch that added it; a scorer that refused
    # to run without it could not score a case on any other branch.
    if hasattr(settings, "value_following_through_contracts"):
        settings.value_following_through_contracts = value_following
    flow = FlowAnalyzer(settings)
    request = AnalyzeRequest(
        target=case["start"],
        chain=case["chain"],
        from_block=int(case["from_block"]),
        to_block=int(case["to_block"]),
        max_depth=int(case.get("max_depth", 2)),
        use_cache=False,
    )
    started = time.time()
    payload = flow.analyze(request, AnalysisBudget(float(os.getenv("CORPUS_BUDGET_SECONDS", "110"))))
    elapsed = time.time() - started
    body = payload.model_dump(mode="json")
    ids = {str(node.get("id", "")).lower() for node in body.get("nodes", [])}
    found = [wallet for wallet in case["reached"] if wallet.lower() in ids]
    meta = body.get("metadata") or {}
    return (
        {
            "found": found,
            "missing": [wallet for wallet in case["reached"] if wallet.lower() not in ids],
            "nodes": meta.get("graph_node_count"),
            "links": meta.get("graph_link_count"),
            "seconds": round(elapsed, 1),
            "warnings": len(meta.get("warnings") or []),
        },
        list(meta.get("warnings") or []),
    )


def _miss_reason(outcome: dict, warnings: list[str]) -> str:
    """Why a labelled wallet did not appear, in the words of the run itself.

    A miss with no reason is a dead end: the point of recording it is to know
    whether the tracer stopped at a contract, ran out of budget, was refused by a
    provider, or simply does not model that hop yet.
    """

    text = " ".join(warnings).lower()
    if not outcome.get("nodes"):
        return "the window read came back empty: no transfers, no nodes"
    if "no token transfers in this window" in text:
        return "the token read returned nothing for this window"
    if "address cap" in text:
        return "the address budget ran out before the wallet was reached"
    # A contract stop is checked before a provider refusal: a trace that ended at
    # a contract ended there whether or not the native read also failed, and the
    # contract is the answer an investigator can act on.
    if "is a contract" in text or "not walked as a wallet" in text:
        return "the trail stopped at a contract that was not followed"
    if "could not be completed" in text or "provider refused" in text or "could not be read" in text:
        return "a provider refused a read the case needed"
    if "not fetched" in text:
        return "a hop below the traced depth was not fetched"
    return "not reached, and the run does not say why"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", default=str(ROOT / "corpus" / "cases.json"))
    parser.add_argument("--value-following", choices=("on", "off"), default="off")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--misses-out",
        default="",
        help="write one JSON record per labelled wallet the run did not reach, with the reason",
    )
    args = parser.parse_args()

    cases = _load(Path(args.corpus))
    results = []
    misses: list[dict] = []
    for case in cases:
        warnings: list[str] = []
        try:
            outcome, warnings = _run(case, args.value_following == "on")
        except Exception as exc:  # noqa: BLE001 - a case that cannot run is a result, not a crash
            outcome = {"found": [], "missing": case["reached"], "error": f"{type(exc).__name__}: {exc}"}
        outcome["id"] = case["id"]
        results.append(outcome)
        for wallet in outcome["missing"]:
            misses.append(
                {
                    "case_id": case["id"],
                    "wallet": wallet.lower(),
                    "chain": case["chain"],
                    "start": case["start"],
                    "window": [case["from_block"], case["to_block"]],
                    "value_following": args.value_following == "on",
                    "reason": _miss_reason(outcome, warnings),
                    "warnings": warnings,
                    "source": case["source"]["url"],
                }
            )

    if args.misses_out:
        target = Path(args.misses_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w") as handle:
            for record in misses:
                handle.write(json.dumps(record, sort_keys=True) + "\n")

    if args.json:
        print(json.dumps(results, indent=2))
        return

    total_labels = sum(len(case["reached"]) for case in cases)
    total_found = sum(len(result["found"]) for result in results)
    print(f"corpus: {len(cases)} case(s), value-following {args.value_following}")
    for result in results:
        line = f"  {result['id']}: {len(result['found'])}/{len(result['found']) + len(result['missing'])} labelled wallets"
        if "error" in result:
            line += f"  ERROR {result['error']}"
        else:
            line += f"  nodes {result['nodes']}  links {result['links']}  {result['seconds']}s"
        print(line)
        for wallet in result["missing"]:
            print(f"      not reached: {wallet}")
    print(f"totals: {total_found}/{total_labels} labelled wallets reached")


if __name__ == "__main__":
    main()
