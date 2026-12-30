"""Decide whether the corpus can train anything yet, and say what it would need.

A miss recorded by the scorer is a wallet the money is known to have reached and
the tracer did not draw. That is a label for the *tracer*: it says the graph is
missing an edge, not that a wallet is criminal. Training the risk model needs a
different label - whether a wallet was part of the crime - which an investigator
or a published finding establishes, not a reachability check.

This script therefore does two things and no more: it counts what the corpus
actually holds, and it refuses to fit anything until the counts support it. The
thresholds are stated in the file so the number is a decision, not a mood.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Why these numbers. The shipped model is logistic with ten features, and a
# coefficient per feature needs tens of examples per feature before it means
# anything; below that the fit is the fit of the last six cases that happened to
# be in the file. Wallets inside one incident are correlated - they share a
# window, a token and often a counterparty - so the effective sample size is
# closer to the number of incidents than to the number of wallets. Hence both a
# wallet floor and an incident floor, and a miss floor so the tracer's own errors
# are represented rather than drowned.
MIN_INCIDENTS = 30
MIN_LABELLED_WALLETS = 300
MIN_MISSES = 60


def _counts(corpus: Path, misses: Path) -> dict:
    cases = json.loads(corpus.read_text())["cases"]
    reached = sum(len(case["reached"]) for case in cases)
    miss_records = []
    if misses.exists():
        miss_records = [json.loads(line) for line in misses.read_text().splitlines() if line.strip()]
    return {
        "incidents": len(cases),
        "labelled_wallets": reached,
        "misses": len(miss_records),
        "reached": reached - len({record["wallet"] for record in miss_records}),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", default=str(ROOT / "corpus" / "cases.json"))
    parser.add_argument("--misses", default=str(ROOT / "corpus" / "misses.jsonl"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    counts = _counts(Path(args.corpus), Path(args.misses))
    shortfall = {
        "incidents": max(0, MIN_INCIDENTS - counts["incidents"]),
        "labelled_wallets": max(0, MIN_LABELLED_WALLETS - counts["labelled_wallets"]),
        "misses": max(0, MIN_MISSES - counts["misses"]),
    }
    ready = not any(shortfall.values())

    if args.json:
        print(json.dumps({"counts": counts, "thresholds": {
            "incidents": MIN_INCIDENTS,
            "labelled_wallets": MIN_LABELLED_WALLETS,
            "misses": MIN_MISSES,
        }, "shortfall": shortfall, "ready": ready}, indent=2))
    else:
        print(f"corpus holds: {counts['incidents']} incident(s), {counts['labelled_wallets']} labelled wallet(s), "
              f"{counts['misses']} recorded miss(es)")
        print(f"training needs: {MIN_INCIDENTS} incidents, {MIN_LABELLED_WALLETS} labelled wallets, {MIN_MISSES} misses")
        if not ready:
            print("not enough labels to train on:")
            for key, value in shortfall.items():
                if value:
                    print(f"  short by {value} {key.replace('_', ' ')}")

    if not ready:
        print("refusing to fit a model to this: the pipeline keeps recording misses instead", file=sys.stderr)
        raise SystemExit(3)

    # Enough labels: the next step is feature extraction for every labelled wallet
    # and a fit against the shipped model's own features. Neither is written yet,
    # and pretending otherwise would be the thing this script exists to prevent.
    print("enough labels to train; feature extraction and the fit are the next commit", file=sys.stderr)
    raise SystemExit(4)


if __name__ == "__main__":
    main()
