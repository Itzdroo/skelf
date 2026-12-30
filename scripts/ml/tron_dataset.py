"""Build TRON training rows from the labelled set, resumably and within a rate limit.

The label file names the wallets; this fetches each one's TRC-20 history from
TronGrid and turns it into the cross-chain-correct feature vector that
``app/services/ml/tron_features.py`` computes. Nothing here fits a model: the rows
are written to disk so a run that is throttled or stopped can be resumed without
asking the chain twice.

Two facts about TronGrid shape this:

* the unauthenticated budget answers about a request a second and then returns
  429, so every request is spaced, retried with backoff, and cached;
* history is paginated by fingerprint, and a wallet with more than one page is
  not a thin wallet - it is a busy one, and dropping it would bias the set the
  same way the Ethereum set is biased by its page cap.

    python scripts/ml/tron_dataset.py --labels /downloads/tron_labelled_wallets.csv \
        --out /tmp/tron-rows.jsonl --per-class 200
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.services.ml.tron_features import FEATURE_NAMES, TronTransfer, build_profiles  # noqa: E402

BASE = "https://api.trongrid.io/v1/accounts/{address}/transactions/trc20"
MIN_TRANSFERS = 4
MAX_PAGES = 2


class TronGrid:
    """One request at a time, cached on disk, resumable."""

    def __init__(self, cache_dir: Path, api_key: str | None = None, min_interval: float = 1.1) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.api_key = api_key
        self.min_interval = min_interval
        self._last = 0.0

    def _wait(self) -> None:
        gap = time.monotonic() - self._last
        if gap < self.min_interval:
            time.sleep(self.min_interval - gap)
        self._last = time.monotonic()

    def _get(self, url: str) -> dict | None:
        headers = {"User-Agent": "skelf-tron-dataset/1"}
        if self.api_key:
            headers["TRON-PRO-API-KEY"] = self.api_key
        for attempt in range(4):
            self._wait()
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    time.sleep(2 ** (attempt + 1))
                    continue
                return None
            except Exception:
                time.sleep(1.5)
        return None

    def transfers(self, address: str) -> list[dict] | None:
        # The page budget is part of the key: a cached capped read must not be
        # returned for a request that asked for more pages, or raising the cap
        # would silently reuse the rows it was meant to replace.
        key = hashlib.sha256(f"{address}|pages={MAX_PAGES}".encode()).hexdigest()[:32]
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text())
        rows: list[dict] = []
        url = BASE.format(address=address) + "?limit=200&only_confirmed=true"
        for _ in range(MAX_PAGES):
            payload = self._get(url)
            if payload is None:
                return None
            rows.extend(payload.get("data") or [])
            fingerprint = (payload.get("meta") or {}).get("fingerprint")
            if not fingerprint:
                break
            url = BASE.format(address=address) + f"?limit=200&only_confirmed=true&fingerprint={fingerprint}"
        path.write_text(json.dumps(rows))
        return rows


def to_transfers(rows: list[dict]) -> list[TronTransfer]:
    out: list[TronTransfer] = []
    for item in rows:
        try:
            info = item["token_info"]
            out.append(
                TronTransfer(
                    contract=str(info["address"]),
                    from_address=str(item["from"]),
                    to_address=str(item["to"]),
                    amount=float(item["value"]) / (10 ** int(info.get("decimals", 6))),
                    block=int(item["block_timestamp"]),
                    timestamp_ms=int(item["block_timestamp"]),
                )
            )
        except Exception:
            continue
    return out


def row_for(client: TronGrid, address: str, label: int, source: str) -> tuple[dict | None, str]:
    rows = client.transfers(address)
    if rows is None:
        return None, "refused"
    transfers = to_transfers(rows)
    if len(transfers) < MIN_TRANSFERS:
        return None, "thin"
    profiles = build_profiles(transfers)
    vector = profiles.get(address)
    if vector is None:
        return None, "not_in_own_history"
    return {
        "address": address,
        "label": label,
        "source": source,
        "transfers": len(transfers),
        "features": {name: float(vector[name]) for name in FEATURE_NAMES},
    }, "ok"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("/tmp/tron-rows.jsonl"))
    parser.add_argument("--cache", type=Path, default=Path("/tmp/tron-cache"))
    parser.add_argument("--per-class", type=int, default=200)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--pages", type=int, default=None, help="pages per wallet; the cache key includes it")
    args = parser.parse_args()

    global MAX_PAGES
    if args.pages:
        MAX_PAGES = args.pages
    client = TronGrid(args.cache, api_key=args.api_key)
    labelled = list(csv.DictReader(args.labels.open()))
    done = {json.loads(line)["address"] for line in args.out.read_text().splitlines() if line.strip()} if args.out.exists() else set()

    counts = {"ok": 0, "thin": 0, "refused": 0, "not_in_own_history": 0}
    per_class = {0: 0, 1: 0}
    with args.out.open("a") as handle:
        for entry in labelled:
            label = int(entry["label"])
            if per_class[label] >= args.per_class:
                continue
            address = entry["address"]
            if address in done:
                per_class[label] += 1
                continue
            row, reason = row_for(client, address, label, entry.get("source", ""))
            counts[reason] += 1
            if row is not None:
                handle.write(json.dumps(row) + "\n")
                handle.flush()
                per_class[label] += 1
            if reason == "refused":
                print("refused; stopping so the cache can be resumed", file=sys.stderr)
                break
    print(json.dumps({"counts": counts, "per_class": per_class, "out": str(args.out)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
