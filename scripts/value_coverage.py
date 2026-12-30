"""How much of a case's moved value the payload actually read.

The user's bar is "read 100% of the input data", and this is the measurement that
says whether it is met, per case and per asset. Two numbers per asset: what the
published account says moved, and what our payload read in the same units. No
dollar conversion, because that needs a price source this repository does not
carry and an invented price would hide the thing being measured.

Every shortfall is reported with its cause, kept apart rather than blended:

* window  - the read stopped at a block cap, so value outside it was never asked
* decode  - the window was read and something inside it was not turned into a
            transfer: an asset the decoder does not handle, a token whose
            decimals could not be read
* refuse  - a provider refused or failed a read

    python scripts/value_coverage.py --case bybit --rpc-url https://...
    python scripts/value_coverage.py --all --json /tmp/coverage.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings  # noqa: E402
from app.models.schemas import AnalyzeRequest  # noqa: E402
from app.services.pipeline import FlowAnalyzer  # noqa: E402

CASES_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "benchmark_cases.json"


def load_cases(path: Path | None = None) -> dict[str, dict]:
    payload = json.loads(Path(path or CASES_PATH).read_text())
    return {case["id"]: case for case in payload["cases"]}


def read_totals(events, *, root: str | None = None) -> dict[str, float]:
    """Value read per asset symbol, in the asset's own units.

    With ``root``, only what left that address counts. The published figure for a
    case is what the case lost, and a trace also reads the funding that came in:
    Euler's window carries 88,752 ETH out of the root and another 88,752 in from
    the pools that funded the exploit, so summing every event reports 200% of a
    loss. A gross flow is not a loss, and coverage has to compare like with like.
    """

    totals: dict[str, float] = {}
    for event in events:
        if root is not None and event.from_address.lower() != root.lower():
            continue
        totals[event.token_symbol] = totals.get(event.token_symbol, 0.0) + float(event.amount)
    return totals


def coverage_rows(case: dict, totals: dict[str, float]) -> list[dict]:
    """One row per published asset: what moved, what was read, and the share."""

    rows = []
    for published in case.get("published") or []:
        symbol = published["symbol"]
        moved = float(published["amount"])
        read = float(totals.get(symbol, 0.0))
        rows.append(
            {
                "symbol": symbol,
                "published": moved,
                "read": read,
                "coverage": (read / moved) if moved else None,
            }
        )
    return rows


def run_case(case: dict, *, rpc_url: str, max_block_range: int, native_root: bool) -> dict:
    # The chain client resolves its endpoint from the environment, not from the
    # settings object, so the harness sets it there.
    os.environ.setdefault("ETHEREUM_RPC_URL", rpc_url)
    settings = Settings(
        cache_enabled=False,
        ethereum_rpc_url=rpc_url,
        # Settings(...) does not read the environment - only the from_env path
        # does - so the native explorer is passed explicitly or the provider falls
        # back to Etherscan's own base and a key nobody set.
        etherscan_history_base_url=os.environ.get(
            "ETHERSCAN_HISTORY_BASE_URL", "https://api.etherscan.io/v2/api"
        ),
        etherscan_history_api_key=os.environ.get("ETHERSCAN_HISTORY_API_KEY") or None,
        max_block_range=max_block_range,
        native_read_root_when_tokens=native_root,
        persistence_path=Path("/tmp/value-coverage/cache.sqlite3"),
        analytics_db_path=Path("/tmp/value-coverage/analytics.sqlite3"),
        native_cache_path=Path("/tmp/value-coverage/native.sqlite3"),
    )
    flow = FlowAnalyzer(settings)
    request = AnalyzeRequest(
        target=case["root"],
        from_block=case["from_block"],
        to_block=case["to_block"],
        max_depth=case.get("depth", 2),
        use_cache=False,
    )
    payload = flow.analyze(request)
    # The payload carries what the trace read, per asset, so the measurement is
    # the same whether it ran here or came back from the live demo.
    events = getattr(flow, "last_decoded_events", []) or []
    totals = read_totals(events, root=case["root"]) if events else {}
    rows = coverage_rows(case, totals)
    warnings = list(payload.metadata.warnings or [])
    causes = {
        "window": [w for w in warnings if "block cap" in w or "covers blocks" in w],
        "decode": [w for w in warnings if "decimal" in w.lower() or "could not be read" in w],
        "refuse": [w for w in warnings if "refus" in w.lower() or "failed" in w.lower()],
    }
    return {
        "id": case["id"],
        "root_outflow_read": totals,
        "all_events_read": read_totals(events),
        "rows": rows,
        "assets_read": sorted(totals),
        "causes": causes,
        "note": case.get("note"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--rpc-url", default="https://eth.drpc.org")
    # Free archive endpoints cap a log range (drpc answers 100 blocks and refuses
    # more), so the default chunks small enough to run without a paid provider.
    parser.add_argument("--max-block-range", type=int, default=100)
    parser.add_argument("--native-root", action="store_true", help="read the traced wallet's own coin in a mixed window")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args()

    cases = load_cases()
    wanted = list(cases) if args.all else args.case
    if not wanted:
        parser.error("choose --case <id> or --all")
    results = []
    for case_id in wanted:
        case = cases[case_id]
        if not case.get("root"):
            print(f"{case_id}: no root or window; {case.get('note', '')}")
            continue
        result = run_case(case, rpc_url=args.rpc_url, max_block_range=args.max_block_range, native_root=args.native_root)
        results.append(result)
        print(f"\n{result['id']}")
        for row in result["rows"]:
            share = "n/a" if row["coverage"] is None else f"{row['coverage'] * 100:.1f}%"
            print(f"  {row['symbol']:<8} published {row['published']:>18,.2f}  read {row['read']:>18,.2f}  {share}")
        for cause, lines in result["causes"].items():
            for line in lines:
                print(f"  {cause}: {line}")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
