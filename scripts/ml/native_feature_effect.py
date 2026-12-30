"""What native rows do to the transfer-behaviour features, measured not guessed.

The native read does not touch the model: no weight, no band, no feature code
changed. What changes is the input, and the input is the whole point of a
behaviour feature. ``build_profiles`` builds one vector per wallet over every
transfer in the case, so a native row adds value, transfers and a token breadth
to that wallet's vector - which moves out-in ratio, activity volume, token
breadth, top-recipient share and roundtrip ratio at once, on a model that was
fitted on token-only rows.

This script reads a payload from the running app and prints what the features and
the scores actually look like for a case whose rows are native, so the effect can
be quoted from a measurement rather than described from the shape of the code.

    python -m scripts.ml.native_feature_effect payload.json [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

NATIVE_ASSET_CONTRACT = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"


def _summary(payload: dict) -> dict:
    vectors = payload.get("wallet_features") or []
    native_vectors = [
        row for row in vectors if str(row.get("contract_address", "")).lower() == NATIVE_ASSET_CONTRACT
    ]
    token_vectors = [row for row in vectors if row not in native_vectors]
    ranking = (payload.get("ml_risk") or {}).get("ranking") or []
    by_address = {str(row.get("address", "")).lower(): row for row in ranking}

    wallets: dict[str, dict] = {}
    for row in vectors:
        address = str(row.get("address", "")).lower()
        entry = wallets.setdefault(address, {"address": row.get("address"), "assets": [], "scored": by_address.get(address)})
        entry["assets"].append(
            {
                "token": row.get("token_symbol"),
                "contract": row.get("contract_address"),
                "event_count": row.get("event_count"),
                "total_in": row.get("total_in"),
                "total_out": row.get("total_out"),
                "unique_counterparty_count": row.get("unique_counterparty_count"),
                "out_in_ratio": row.get("out_in_ratio"),
                "token_breadth": None,
            }
        )

    return {
        "target": (payload.get("metadata") or {}).get("target"),
        "native_transfer_count": (payload.get("metadata") or {}).get("native_transfer_count", 0),
        "wallets": len(wallets),
        "wallets_with_native_rows": len({str(row.get("address", "")).lower() for row in native_vectors}),
        "wallets_with_only_native_rows": len(
            {
                str(row.get("address", "")).lower()
                for row in native_vectors
            }
            - {str(row.get("address", "")).lower() for row in token_vectors}
        ),
        "wallets_scored": len(ranking),
        "scores": [
            {
                "address": row.get("address"),
                "score": row.get("score"),
                "band": row.get("band"),
                "transfers_used": row.get("transfers_used"),
                "drivers": [driver.get("label") for driver in row.get("drivers") or []],
            }
            for row in ranking
        ],
        "per_wallet": list(wallets.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path, help="a JSON payload from /api/analyze")
    parser.add_argument("--json", action="store_true", help="print the measurement as JSON")
    args = parser.parse_args(argv)

    payload = json.loads(args.payload.read_text())
    result = _summary(payload)
    if args.json:
        print(json.dumps(result, indent=1))
        return 0
    print(f"case {result['target']}: {result['native_transfer_count']} native row(s), {result['wallets']} wallet(s) with a feature vector")
    print(f"  {result['wallets_with_native_rows']} wallet(s) carry native rows, {result['wallets_with_only_native_rows']} exist only because of them")
    print(f"  the model scored {result['wallets_scored']} wallet(s) on these features")
    for row in result["scores"]:
        drivers = ", ".join(row["drivers"])
        print(f"    {row['address']} score={row['score']} band={row['band']} transfers={row['transfers_used']} drivers={drivers}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
