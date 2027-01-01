"""Where the published bad wallet lands in Skelf's ranking, per documented case.

One measurement per case: the rank of the wallet a public account names, inside
the ordering Skelf produced for the same wallet and window. Top 1, top 3, top 5,
rank N, or not found - and nothing averaged.

Two things are recorded for every case, kept apart:

* what the shipped deployment does with the case as published - the 5-block
  range cap and the trace-size estimate are deployment limits, and either can
  refuse a window before any ranking exists. That refusal is a finding.
* what the pipeline produces when those instance limits are raised far enough
  for the published window to be read whole. The model, the exit-hop rule, the
  depth, the widening budget and the log/address budgets are all left as shipped.

Providers: token logs come from the JSON-RPC endpoint given on the command line
(drpc by default, 100-block eth_getLogs limit, so block_chunk_size is set to 100).
History and native reads fall back to Routescan's Etherscan-compatible API,
because eth.blockscout.com answers this host with a Cloudflare challenge. That
substitution is recorded in every row.

    python scripts/benchmark_ranking.py --case euler --rpc-url https://eth.drpc.org
    python scripts/benchmark_ranking.py --all --json /tmp/ranking.json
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
from app.services.pipeline import FlowAnalyzer, estimate_root_load  # noqa: E402

CASES_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "benchmark_ranking_cases.json"
DEPLOYED_BLOCK_CAP = 5


class BenchSettings(Settings):
    """Settings with the contract-root window limit declared, so it can be raised.

    The pipeline reads this with getattr(settings, "contract_root_max_blocks", 200),
    so it is a real knob with a 200-block default that is not on the Settings model.
    Declaring it here is the only way to lift it for a published window.
    """

    contract_root_max_blocks: int = 200
ROUTESCAN = "https://api.routescan.io/v2/network/mainnet/evm/1/etherscan/api"


def load_cases(path: Path | None = None) -> dict[str, dict]:
    payload = json.loads(Path(path or CASES_PATH).read_text())
    return {case["id"]: case for case in payload["cases"]}


def build_settings(case: dict, *, rpc_url: str, native_root: bool, widen: int,
                   estimate_seconds: int, analysis_timeout: int,
                   log_budget: int, address_budget: int, max_block_range: int,
                   contract_blocks: int = 200) -> Settings:
    os.environ.setdefault("ETHEREUM_RPC_URL", rpc_url)
    settings = BenchSettings(
        cache_enabled=False,
        ethereum_rpc_url=rpc_url,
        block_chunk_size=100,
        max_block_range=max_block_range,
        etherscan_history_base_url=ROUTESCAN,
        etherscan_history_api_key="routescan-keyless",
        native_read_root_when_tokens=native_root,
        ml_history_wallets=widen,
        analysis_estimate_seconds=estimate_seconds,
        analysis_timeout_seconds=analysis_timeout,
        analysis_log_budget=log_budget,
        analysis_address_budget=address_budget,
        persistence_path=Path("/tmp/bench-cache/cache.sqlite3"),
        analytics_db_path=Path("/tmp/bench-cache/analytics.sqlite3"),
        native_cache_path=Path("/tmp/bench-cache/native.sqlite3"),
        contract_root_max_blocks=contract_blocks,
    )
    return settings


def shipped_refusal(case: dict, *, rpc_url: str, native_root: bool) -> str | None:
    """What the deployment as shipped says about this window, before any ranking."""

    window = int(case["to_block"]) - int(case["from_block"]) + 1
    if window > DEPLOYED_BLOCK_CAP:
        return (f"refused by the deployed 5-block range cap: the window is {window} blocks, "
                f"and a trace would read the first 5 and report the rest as cut")
    settings = build_settings(case, rpc_url=rpc_url, native_root=native_root, widen=25,
                              estimate_seconds=90, analysis_timeout=120,
                              log_budget=5_000, address_budget=400, max_block_range=DEPLOYED_BLOCK_CAP)
    flow = FlowAnalyzer(settings)
    client = flow.client_for(case.get("chain", "ethereum"))
    try:
        client.ensure_connected()
        estimate_root_load(
            case.get("chain", "ethereum"),
            client,
            case["root"],
            int(case["from_block"]),
            int(case["to_block"]),
            5_000,
            400,
            15.0,
            200,
            depth=int(case.get("depth", 2)),
            widen_pages=2,
            widen_wallets=25,
            seconds_budget=90.0,
            call_seconds_floor=0.15,
        )
    except Exception as exc:
        return f"refused by the trace-size estimate: {exc}"
    return None


def run_case(case: dict, *, rpc_url: str, native_root: bool, widen: int,
             estimate_seconds: int, analysis_timeout: int,
             log_budget: int, address_budget: int, contract_blocks: int = 200,
             extend: int = 0) -> dict:
    to_block = int(case["to_block"]) + int(extend)
    window = to_block - int(case["from_block"]) + 1
    settings = build_settings(case, rpc_url=rpc_url, native_root=native_root, widen=widen,
                              estimate_seconds=estimate_seconds, analysis_timeout=analysis_timeout,
                              log_budget=log_budget, address_budget=address_budget,
                              max_block_range=max(window, DEPLOYED_BLOCK_CAP),
                              contract_blocks=contract_blocks)
    flow = FlowAnalyzer(settings)
    request = AnalyzeRequest(
        # The chain was left out, so a TRON root was validated as an Ethereum
        # address and refused before the trace began. The harness measures TRON
        # in shadow, and it cannot measure what it cannot ask for.
        chain=case.get("chain", "ethereum"),
        target=case["root"],
        from_block=int(case["from_block"]),
        to_block=to_block,
        max_depth=int(case.get("depth", 2)),
        use_cache=False,
    )
    started = time.time()
    row: dict = {"id": case["id"], "window_blocks": window}
    try:
        payload = flow.analyze(request)
    except Exception as exc:  # a case we cannot run is a finding, not a crash
        row.update({"ran": False, "error": f"{type(exc).__name__}: {exc}",
                    "seconds": round(time.time() - started, 1)})
        return row
    row["seconds"] = round(time.time() - started, 1)
    meta = payload.metadata
    row.update({
        "ran": True,
        "decoded_events": meta.decoded_event_count,
        "native_transfers": meta.native_transfer_count,
        "graph_nodes": meta.graph_node_count,
        "graph_links": meta.graph_link_count,
        "read_from_block": meta.from_block,
        "read_to_block": meta.to_block,
        "warnings": list(meta.warnings or []),
    })
    # What the case could not read, carried on the row. A provider that serves a
    # partial day changes the graph, and without this the same case reads as two
    # different facts depending on who answered.
    coverage = getattr(payload, "coverage", None)
    if coverage is not None:
        row["coverage"] = {
            "blocks_requested": getattr(coverage, "blocks_requested", None),
            "blocks_read_for_tokens": getattr(coverage, "blocks_read_for_tokens", None),
            "blocks_not_read": getattr(coverage, "blocks_not_read", None),
            "blocks_not_read_reason": getattr(coverage, "blocks_not_read_reason", None),
            "wallets_discovered": getattr(coverage, "wallets_discovered", None),
            "wallets_queried": getattr(coverage, "wallets_queried", None),
            "inflow_from_unqueried_share": getattr(coverage, "inflow_from_unqueried_share", None),
            "stopped_early": getattr(coverage, "stopped_early", None),
            "stopped_reason": getattr(coverage, "stopped_reason", None),
        }
    ml = payload.ml_risk
    if ml is None:
        row.update({"ranking_kind": "none", "ranking": [], "structural_order": []})
        return row
    row["exit_hop"] = ml.exit_hop.address if ml.exit_hop else None
    row["exit_hop_token"] = ml.exit_hop.token_symbol if ml.exit_hop else None
    row["ranking_kind"] = "model" if ml.ranking else ("structural" if ml.structural_order else "none")
    # Why a case has no ranking at all is the finding, not an absence: the note
    # says whether the money did not move, the model is off for this chain, or the
    # window was too thin to order.
    row["ranking_note"] = str(getattr(ml, "note", "") or "")
    row["ranking"] = [
        {"rank": w.rank, "address": w.address, "score": round(w.score, 4), "band": w.band,
         "hops": w.hops_from_exit_hop, "transfers_used": w.transfers_used,
         "drivers": [d.feature for d in (w.drivers or [])]}
        for w in ml.ranking
    ]
    row["structural_order"] = [
        {"rank": w.rank, "address": w.address, "role": w.role, "net": round(w.net, 4),
         "received": round(w.received, 4), "sent": round(w.sent, 4), "hops": w.hops_from_root}
        for w in ml.structural_order
    ]
    row["recipients"] = [
        {"address": r.address, "received_from": r.received_from, "amount": r.amount,
         "token": r.token_symbol, "hops": r.hops_from_exit_hop}
        for r in ml.recipients
    ]
    row["recipients_total"] = ml.recipients_total
    order = row["ranking"] or row["structural_order"]
    index = {entry["address"].lower(): entry["rank"] for entry in order}
    in_graph = {str(n.id).lower() for n in payload.nodes}
    hits = []
    for bad in case.get("known_bad", []):
        addr = bad["address"].lower()
        hits.append({
            "address": bad["address"],
            "what": bad.get("what"),
            "rank": index.get(addr),
            "is_exit_hop": bool(row["exit_hop"] and row["exit_hop"].lower() == addr),
            "in_graph": addr in in_graph,
            "in_recipients": any(r["address"].lower() == addr for r in row["recipients"]),
        })
    row["known_bad"] = hits
    return row


def bucket(rank: int | None) -> str:
    if rank is None:
        return "not found"
    if rank <= 1:
        return "top 1"
    if rank <= 3:
        return "top 3"
    if rank <= 5:
        return "top 5"
    return f"rank {rank}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--rpc-url", default="https://gateway.tenderly.co/public/mainnet")
    parser.add_argument("--native-root", action="store_true", default=True)
    parser.add_argument("--widen", type=int, default=25)
    parser.add_argument("--estimate-seconds", type=int, default=900)
    parser.add_argument("--analysis-timeout", type=int, default=1200)
    parser.add_argument("--log-budget", type=int, default=5000)
    parser.add_argument("--address-budget", type=int, default=400)
    parser.add_argument("--skip-shipped-check", action="store_true")
    parser.add_argument("--contract-blocks", type=int, default=2000)
    parser.add_argument("--extend", type=int, default=0)
    parser.add_argument("--tag", type=str, default="")
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--cases-file", type=Path, default=None)
    args = parser.parse_args()

    cases = load_cases(args.cases_file)
    chosen = list(cases.values()) if args.all else [cases[c] for c in args.case]
    rows = []
    for case in chosen:
        print(f"== {case['id']}", flush=True)
        if not case.get("root") or case.get("from_block") is None:
            row = {"id": case["id"], "ran": False,
                   "error": "not runnable: no published root wallet and block window",
                   "shipped_refusal": "not runnable: no published root wallet and block window"}
            rows.append(row)
            print(f"   NOT RUN: {row['error']}")
            if args.json:
                args.json.write_text(json.dumps(rows, indent=2))
            continue
        row = run_case(case, rpc_url=args.rpc_url, native_root=args.native_root, widen=args.widen,
                       estimate_seconds=args.estimate_seconds, analysis_timeout=args.analysis_timeout,
                       log_budget=args.log_budget, address_budget=args.address_budget,
                       contract_blocks=args.contract_blocks, extend=args.extend)
        if args.tag:
            row["variant"] = args.tag
        if not args.skip_shipped_check:
            try:
                row["shipped_refusal"] = shipped_refusal(case, rpc_url=args.rpc_url, native_root=args.native_root)
            except Exception as exc:
                row["shipped_refusal"] = f"shipped check failed: {type(exc).__name__}: {exc}"
        rows.append(row)
        if row.get("shipped_refusal"):
            print(f"   shipped: {row['shipped_refusal'][:160]}")
        if row.get("ran"):
            print(f"   {row['ranking_kind']} order, "
                  f"{len(row.get('ranking') or row.get('structural_order') or [])} wallets, "
                  f"{row['seconds']}s, exit hop {row.get('exit_hop')}")
            for hit in row.get("known_bad", []):
                print(f"   {hit['address']} -> {bucket(hit['rank'])}"
                      f"{' (exit hop)' if hit['is_exit_hop'] else ''}"
                      f"{'' if hit['in_graph'] else ' (not in graph)'}")
        else:
            print(f"   NOT RUN: {row.get('error')}")
        if args.json:
            args.json.write_text(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
