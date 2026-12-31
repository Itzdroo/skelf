"""The headline numbers, derived from the case file rather than typed anywhere.

Every number a page quotes about this benchmark comes from here, so a public
claim and the public file cannot drift apart.

    python scripts/benchmark_ranking_counts.py
    python scripts/benchmark_ranking_counts.py --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

CASES_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "benchmark_ranking_cases.json"


def counts(doc: dict) -> dict:
    cases = doc["cases"]
    ran = [c for c in cases if c.get("result", {}).get("ran")]
    at_exit = [c for c in ran if c["result"].get("published_wallet_outcome") == "exit hop"]
    at_rank = [c for c in ran if str(c["result"].get("published_wallet_outcome", "")).startswith("rank ")]
    not_found = [c for c in ran if c["result"].get("published_wallet_outcome") == "not found"]
    could_not_run = [c for c in cases if not c.get("result", {}).get("ran")]
    ranked_anything = [c for c in ran if (c["result"].get("wallets_ranked") or 0) > 0]
    return {
        "cases": len(cases),
        "ran": len(ran),
        "could_not_run": len(could_not_run),
        "published_wallet_at_exit_hop": len(at_exit),
        "published_wallet_at_a_rank": len(at_rank),
        "published_wallet_not_found": len(not_found),
        "cases_with_any_ranking": len(ranked_anything),
        "cases_ran_ids": [c["id"] for c in ran],
        "could_not_run_ids": [c["id"] for c in could_not_run],
        "at_exit_hop_ids": [c["id"] for c in at_exit],
        "at_a_rank_ids": [(c["id"], c["result"]["published_wallet_outcome"]) for c in at_rank],
        "not_found_ids": [c["id"] for c in not_found],
        "workflow_tests": len(doc.get("workflow_tests", [])),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--cases-file", type=Path, default=CASES_PATH)
    args = parser.parse_args()
    result = counts(json.loads(args.cases_file.read_text()))
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    print(f"cases: {result['cases']}")
    print(f"ran with a usable window: {result['ran']}")
    print(f"could not run: {result['could_not_run']} ({', '.join(result['could_not_run_ids'])})")
    print(f"published wallet at the exit hop: {result['published_wallet_at_exit_hop']} ({', '.join(result['at_exit_hop_ids'])})")
    print(f"published wallet at a rank: {result['published_wallet_at_a_rank']} ({', '.join(f'{i}:{o}' for i, o in result['at_a_rank_ids'])})")
    print(f"published wallet not found: {result['published_wallet_not_found']} ({', '.join(result['not_found_ids'])})")
    print(f"cases where anything was ranked: {result['cases_with_any_ranking']}")
    print(f"workflow tests kept apart: {result['workflow_tests']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
