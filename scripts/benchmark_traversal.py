"""Compare the two traversal variants on the same documented cases.

One row per case per variant: did the requested window get read at all, how much
of it, how long it took, how many wallets came out, and whether the exit hop
survived. The same twelve cases and the same table shape as
scripts/benchmark_ranking.py, so the two can be read side by side.

Variant A reads the part of the window that fits in one pass. Variant B reads the
window in batches with a stored cursor, and is given up to --runs successive runs
of --slot seconds each, which is what "resumable" means in wall-clock terms.

    python scripts/benchmark_traversal.py --variant a --slot 20 --json out/trav_a.json
    python scripts/benchmark_traversal.py --variant b --slot 20 --runs 3 --json out/trav_b.json
"""

from __future__ import annotations

import argparse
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


def settings_for(case: dict, *, rpc_url: str, slot: int, batched: bool, batch_blocks: int) -> Settings:
    os.environ.setdefault("ETHEREUM_RPC_URL", rpc_url)
    return Settings(
        cache_enabled=False,
        ethereum_rpc_url=rpc_url,
        block_chunk_size=100,
        max_block_range=max(1, int(case["to_block"]) - int(case["from_block"]) + 1),
        etherscan_history_base_url=ROUTESCAN,
        etherscan_history_api_key="routescan-keyless",
        native_read_root_when_tokens=True,
        ml_history_wallets=0,
        batched_walk=batched,
        walk_batch_blocks=batch_blocks,
        analysis_estimate_seconds=slot,
        analysis_timeout_seconds=slot,
        persistence_path=Path(f"/tmp/trav-cache/{case['id']}.sqlite3"),
        analytics_db_path=Path("/tmp/trav-cache/analytics.sqlite3"),
        native_cache_path=Path("/tmp/trav-cache/native.sqlite3"),
    )


def one_case(case: dict, *, variant: str, rpc_url: str, slot: int, runs: int, batch_blocks: int) -> dict:
    window = int(case["to_block"]) - int(case["from_block"]) + 1
    batched = variant == "b"
    # A fresh store per case and variant, so a cursor from an earlier case or an
    # earlier run cannot leak into this measurement.
    store = Path(f"/tmp/trav-cache/{case['id']}-{variant}.sqlite3")
    for suffix in ("", "-wal", "-shm"):
        Path(str(store) + suffix).unlink(missing_ok=True)
    settings = settings_for(case, rpc_url=rpc_url, slot=slot, batched=batched, batch_blocks=batch_blocks)
    settings.persistence_path = store
    flow = FlowAnalyzer(settings)
    request = AnalyzeRequest(
        target=case["root"], from_block=int(case["from_block"]), to_block=int(case["to_block"]),
        max_depth=int(case.get("depth", 2)), use_cache=False,
    )
    row = {"id": case["id"], "variant": variant, "window_blocks": window, "runs": 0, "seconds": 0.0}
    read_blocks = 0
    exit_hop = None
    nodes = 0
    last = None
    started = time.time()
    attempts = runs if batched else 1
    for _ in range(attempts):
        budget = AnalysisBudget(slot)
        try:
            payload = flow.analyze(request, budget=budget)
        except Exception as exc:  # a case that cannot run is a finding
            row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            break
        row["runs"] += 1
        last = payload
        coverage = payload.coverage
        if coverage is not None:
            read_blocks = max(read_blocks, int(coverage.blocks_read_for_tokens or 0))
        nodes = max(nodes, int(payload.metadata.graph_node_count or 0))
        if payload.ml_risk and payload.ml_risk.exit_hop:
            exit_hop = payload.ml_risk.exit_hop.address
        if batched:
            job = flow.walk_jobs.load_or_create(
                chain=request.chain, target=request.target, from_block=request.from_block,
                to_block=int(request.to_block), depth=min(int(request.max_depth), 4),
            )
            if job.status == "complete":
                break
    row["seconds"] = round(time.time() - started, 1)
    row["ran"] = last is not None
    row["blocks_read"] = read_blocks
    row["fraction_read"] = round(read_blocks / window, 3) if window else 0.0
    row["complete"] = bool(window and read_blocks >= window)
    row["graph_nodes"] = nodes
    row["exit_hop"] = exit_hop
    if last is not None:
        row["stopped_reason"] = last.metadata.warnings[0][:160] if last.metadata.warnings else ""
        bad = [b["address"].lower() for b in case.get("known_bad", [])]
        row["exit_hop_is_published"] = bool(exit_hop and exit_hop.lower() in bad)
        row["known_bad_in_graph"] = [
            b["address"] for b in case.get("known_bad", [])
            if b["address"].lower() in {str(n.id).lower() for n in last.nodes}
        ]
    return row


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=["a", "b"], required=True)
    parser.add_argument("--slot", type=int, default=20)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--batch-blocks", type=int, default=50)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--rpc-url", default="https://eth.drpc.org")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args()

    cases = [c for c in json.loads(CASES.read_text())["cases"] if c.get("root")]
    if args.case:
        cases = [c for c in cases if c["id"] in set(args.case)]
    rows = []
    for case in cases:
        row = one_case(case, variant=args.variant, rpc_url=args.rpc_url, slot=args.slot,
                       runs=args.runs, batch_blocks=args.batch_blocks)
        rows.append(row)
        print(
            f"{case['id']:10s} read {row['blocks_read']:4d}/{row['window_blocks']:4d} "
            f"({row['fraction_read']:.0%}) {row['seconds']:6.1f}s nodes={row['graph_nodes']:5d} "
            f"exit={'yes' if row['exit_hop'] else 'NO '} runs={row['runs']}"
            + (f" error={row['error'][:60]}" if row.get("error") else ""),
            flush=True,
        )
        if args.json:
            args.json.write_text(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
