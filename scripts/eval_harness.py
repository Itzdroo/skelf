"""Does the ordering put the real thief in the top five, and does it say why.

One number, with its denominator: the share of cases the model has never trained
on where a wallet a public source names as the attacker lands in the top five of
our ordering. Per case it reports the rank, whether it is in the top five, and
the reason the ordering gives for the row that carried the attacker.

Rules this harness holds to, because a rate is only worth as much as its corpus:

* a case enters the corpus only with a named attacker and a source URL. A case
  without either is rejected and named, never silently dropped.
* an address we have not labelled is never counted as a negative. There is no
  false-positive number in this file: the model is trained on positives and
  unlabelled rows, so any "clean wallet" count here would be a claim about rows
  nobody checked.
* a case whose attacker appears in the training rows is not held out, and it is
  counted separately rather than folded into the rate.

    python scripts/eval_harness.py --validate
    python scripts/eval_harness.py --all --rpc-url https://eth.drpc.org --json /tmp/eval.json
    python scripts/eval_harness.py --from-results /tmp/eval.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_ranking import CASES_PATH, ROUTESCAN, build_settings, run_case  # noqa: E402

FROZEN_HISTORY = Path(__file__).resolve().parents[1] / "app" / "data" / "ml" / "frozen_full_history.json"
FROZEN_SET = Path(__file__).resolve().parents[1] / "app" / "data" / "ml" / "frozen_set.json"
TOP_N = 5


def training_addresses() -> set[str]:
    """Every address the shipped model was fitted on.

    Read from the frozen rows rather than guessed from a split: a case whose
    attacker is in here is not a held-out case, whatever the corpus says.
    """

    addresses: set[str] = set()
    history = json.loads(FROZEN_HISTORY.read_text())
    for row in history.get("rows", []):
        address = str(row.get("address", "")).strip().lower()
        if address:
            addresses.add(address)
    frozen = json.loads(FROZEN_SET.read_text())
    for outcome in frozen.get("outcomes", {}).values():
        for row in outcome.get("rows", []) if isinstance(outcome, dict) else []:
            address = str(row.get("address", "")).strip().lower() if isinstance(row, dict) else ""
            if address:
                addresses.add(address)
    return addresses


def validate_corpus(cases: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split the corpus into cases that may be scored and cases that may not."""

    accepted: list[dict] = []
    rejected: list[dict] = []
    for case in cases:
        problems: list[str] = []
        named = [bad for bad in case.get("known_bad", []) if str(bad.get("address", "")).strip()]
        if not named:
            problems.append("no named attacker")
        if not str(case.get("source", "")).strip():
            problems.append("no source URL")
        for bad in named:
            if not str(bad.get("source", "") or case.get("source", "")).strip():
                problems.append(f"attacker {bad['address']} has no source")
                break
        for key in ("root", "from_block", "to_block"):
            if case.get(key) in (None, ""):
                problems.append(f"no {key}")
        if problems:
            rejected.append({"id": case.get("id", "?"), "problems": sorted(set(problems))})
        else:
            accepted.append(case)
    return accepted, rejected


def score_case(row: dict, case: dict, trained: set[str]) -> dict:
    """What the ordering did with the attacker on one case."""

    order = row.get("ranking") or row.get("structural_order") or []
    by_address = {str(entry.get("address", "")).lower(): entry for entry in order}
    named = [
        str(bad["address"]).strip().lower()
        for bad in case.get("known_bad", [])
        if str(bad.get("address", "")).strip()
    ]
    found = [(by_address[address]["rank"], address) for address in named if address in by_address]
    best_rank, best_address = min(found) if found else (None, None)
    explanation = ""
    if best_address:
        explanation = str(by_address[best_address].get("explanation") or "")
    leaked = sorted(address for address in named if address in trained)
    return {
        "id": case["id"],
        "attacker_rank": best_rank,
        "in_top_5": bool(best_rank is not None and best_rank <= TOP_N),
        "in_top_25": bool(best_rank is not None and best_rank <= 25),
        "ranking_kind": row.get("ranking_kind", "none"),
        "ranked_rows": len(order),
        "reason": explanation,
        "exit_hop_is_attacker": any(
            str(hit.get("address", "")).lower() == str(row.get("exit_hop") or "").lower() for hit in row.get("known_bad", [])
        ),
        "held_out": not leaked,
        "attacker_in_training": leaked,
        "error": row.get("error"),
    }


def summarise(scored: list[dict]) -> dict:
    """The number, and the denominators it is a number of."""

    ran = [row for row in scored if not row["error"]]
    held_out = [row for row in ran if row["held_out"]]
    ranked = [row for row in held_out if row["ranked_rows"] > 0]
    top5_held_out = sum(1 for row in held_out if row["in_top_5"])
    top5_ranked = sum(1 for row in ranked if row["in_top_5"])
    return {
        "cases_in_corpus": len(scored),
        "cases_run": len(ran),
        "cases_held_out": len(held_out),
        "cases_held_out_with_a_ranking": len(ranked),
        "top5_hits_on_held_out": top5_held_out,
        "top5_rate_of_held_out_cases": round(top5_held_out / len(held_out), 4) if held_out else None,
        "top5_rate_of_held_out_cases_with_a_ranking": round(top5_ranked / len(ranked), 4) if ranked else None,
        "held_out_without_a_ranking": [
            row["id"] for row in held_out if row["ranked_rows"] == 0
        ],
        "leaked_cases": [row["id"] for row in scored if not row["held_out"]],
        "errors": {row["id"]: row["error"] for row in scored if row["error"]},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=CASES_PATH)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--rpc-url", default="https://eth.drpc.org")
    parser.add_argument("--widen", type=int, default=25)
    parser.add_argument("--log-budget", type=int, default=5_000)
    parser.add_argument("--address-budget", type=int, default=400)
    parser.add_argument("--validate", action="store_true", help="check the corpus and stop")
    parser.add_argument("--from-results", type=Path, help="score an existing results file")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)

    payload = json.loads(Path(args.corpus).read_text())
    cases = payload["cases"] if isinstance(payload, dict) else payload
    accepted, rejected = validate_corpus(cases)
    trained = training_addresses()

    if args.validate:
        print(json.dumps({"accepted": [case["id"] for case in accepted], "rejected": rejected,
                          "training_addresses": len(trained)}, indent=1))
        return 0

    if args.from_results:
        results = json.loads(args.from_results.read_text())
        rows = {row["id"]: row for row in results.get("cases", [])}
    else:
        selected = [case for case in accepted if args.all or case["id"] in args.case]
        if not selected:
            parser.error("name a case with --case, or --all")
        rows = {}
        for case in selected:
            row = run_case(case, rpc_url=args.rpc_url, native_root=True, widen=args.widen,
                           estimate_seconds=90, analysis_timeout=180, log_budget=args.log_budget,
                           address_budget=args.address_budget)
            rows[case["id"]] = row

    scored = [score_case(rows[case["id"]], case, trained) for case in accepted if case["id"] in rows]
    summary = summarise(scored)
    out = {"summary": summary, "cases": scored, "rejected": rejected}
    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
