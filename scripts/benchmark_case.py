"""One documented case, measured: coverage, wall time, graph, exit hop, hash.

The traversal benchmark compares variants across cases; this measures a single
case at whatever window and budget you ask for, which is what a case file has to
be checked against before anyone publishes it.

    export ETHEREUM_RPC_URL="<keyed endpoint>"
    python scripts/benchmark_case.py --case wazirx --budget 90
    python scripts/benchmark_case.py --case wazirx --budget 90 --to-block 20334000
    python scripts/benchmark_case.py --case wazirx --budget 90 --tag run2

It prints wall time, blocks read against blocks requested, nodes, links, decoded
events, the exit hop's asset and block, the ranking size, and a hash of the parts
of the payload that must not move between runs of the same case (graph, exit hop,
ranking, value read, findings). Two runs with the same hash are byte-identical
where it matters; a budget-cut run is not expected to match.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings  # noqa: E402
from app.models.schemas import AnalyzeRequest  # noqa: E402
from app.services.pipeline import AnalysisBudget, FlowAnalyzer  # noqa: E402

CASES = Path(__file__).resolve().parents[1] / "app" / "data" / "benchmark_ranking_cases.json"
ROUTESCAN = "https://api.routescan.io/v2/network/mainnet/evm/1/etherscan/api"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True)
    parser.add_argument("--budget", type=int, default=90)
    parser.add_argument("--to-block", type=int, default=None)
    parser.add_argument("--tag", default="run1")
    parser.add_argument("--batched", action="store_true", default=True)
    parser.add_argument("--batch-blocks", type=int, default=50)
    parser.add_argument("--widen", type=int, default=0)
    parser.add_argument("--rpc-url", default=os.environ.get("ETHEREUM_RPC_URL", "https://eth.drpc.org"))
    parser.add_argument("--print-highlight", action="store_true",
                        help="include the rendered first highlight, which is the sentence a buyer reads first")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args()

    # The chain config reads this from the environment, not from Settings, so it
    # has to be set before any client is built.
    os.environ["ETHEREUM_RPC_URL"] = args.rpc_url
    case = {c["id"]: c for c in json.loads(CASES.read_text())["cases"]}[args.case]
    to_block = args.to_block or int(case["to_block"])
    scratch = Path(f"/tmp/bench-case/{args.tag}")
    settings = Settings(
        cache_enabled=False,
        ethereum_rpc_url=args.rpc_url,
        block_chunk_size=100,
        max_block_range=to_block - int(case["from_block"]) + 1,
        etherscan_history_base_url=ROUTESCAN,
        etherscan_history_api_key="routescan-keyless",
        batched_walk=args.batched,
        walk_batch_blocks=args.batch_blocks,
        ml_history_wallets=args.widen,
        analysis_estimate_seconds=args.budget,
        analysis_timeout_seconds=args.budget,
        persistence_path=scratch / "case.sqlite3",
        analytics_db_path=scratch / "analytics.sqlite3",
        native_cache_path=scratch / "native.sqlite3",
    )
    flow = FlowAnalyzer(settings)
    started = time.time()
    payload = flow.analyze(
        AnalyzeRequest(
            target=case["root"], from_block=int(case["from_block"]), to_block=to_block,
            max_depth=int(case.get("depth", 2)), use_cache=False,
        ),
        budget=AnalysisBudget(args.budget),
    )
    seconds = time.time() - started
    body = payload.model_dump(mode="json")
    core = {key: body.get(key) for key in ("nodes", "links", "ml_risk", "value_read", "anomalies")}
    digest = hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]
    ml = payload.ml_risk
    coverage = payload.coverage
    row = {
        "case": args.case,
        "tag": args.tag,
        "to_block": to_block,
        "seconds": round(seconds, 1),
        "blocks_read": coverage.blocks_read_for_tokens if coverage else 0,
        "blocks_requested": coverage.blocks_requested if coverage else 0,
        "nodes": payload.metadata.graph_node_count,
        "links": payload.metadata.graph_link_count,
        "events": payload.metadata.decoded_event_count,
        "exit_hop": ml.exit_hop.address if ml and ml.exit_hop else None,
        "exit_asset": ml.exit_hop.token_symbol if ml and ml.exit_hop else None,
        "exit_block": ml.exit_hop.block_number if ml and ml.exit_hop else None,
        "ranking": len(ml.ranking) if ml else 0,
        "hash": digest,
        "decode_cut": any("decoding transfers" in w for w in payload.metadata.warnings),
    }
    if args.print_highlight:
        highlights = payload.report.highlights or []
        row["first_highlight"] = highlights[0] if highlights else None
    print(json.dumps(row, indent=2))
    if args.json:
        args.json.write_text(json.dumps(row, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
