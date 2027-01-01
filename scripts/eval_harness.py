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
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_ranking import CASES_PATH, ROUTESCAN, build_settings, run_case  # noqa: E402

FROZEN_HISTORY = Path(__file__).resolve().parents[1] / "app" / "data" / "ml" / "frozen_full_history.json"
FROZEN_SET = Path(__file__).resolve().parents[1] / "app" / "data" / "ml" / "frozen_set.json"
TOP_N = 5


EVM_CHAINS = {"ethereum", "bsc", "polygon", "optimism", "arbitrum", "avalanche"}
CORPUS_FIELDS = (
    "case_id", "name", "chain", "victim_root_address", "attacker_address",
    "other_named_attacker_addresses", "incident_date", "window_start_utc", "window_end_utc",
    "window_precision", "stated_time_or_block", "amount_usd", "source_url", "evidence_quote",
    "attribution_confidence", "status", "onchain_verified",
)


def load_labelled_corpus(path: Path) -> list[dict]:
    """The corpus as the mining agent publishes it, row for row.

    The format is fixed: one row per case-chain leg, one labelled positive, no
    negatives, a source URL and a verbatim quote per row. A row missing either is
    kept in the file and refused by name here, so the corpus cannot quietly grow a
    case nobody can check.
    """

    payload = json.loads(Path(path).read_text())
    rows = payload if isinstance(payload, list) else payload.get("cases") or payload.get("rows") or []
    return [dict(row) for row in rows if isinstance(row, dict)]


def classify(row: dict) -> tuple[str, str]:
    """Why a row can or cannot be scored, in one bucket each.

    Out of scope is not a miss. An attacker wallet on a chain we cannot trace, or
    a row with no victim address to trace from, is counted separately and never
    folded into a rate - a case we could not run says nothing about the ordering.
    """

    chain = str(row.get("chain") or "").strip().lower()
    root = str(row.get("victim_root_address") or "").strip()
    attacker = str(row.get("attacker_address") or "").strip()
    if not attacker:
        return "rejected_no_attacker", ""
    if not str(row.get("source_url") or "").strip():
        return "rejected_no_source", ""
    if chain == "tron":
        if not root:
            return "out_of_scope_no_victim_root", "no root address to trace from; attacker-only row"
        if str(row.get("status") or "") != "full":
            return "out_of_scope_half_case", "half case: no window to rank in"
        # TRON is measured in shadow. The product keeps it rank-free; this harness
        # computes the ordering, records it here and in the branch artifact, and
        # nothing it produces is ever rendered for a buyer.
        return "eligible_shadow_tron", "shadow: computed for measurement only, never rendered"
    if chain not in EVM_CHAINS:
        return f"out_of_scope_chain_{chain or 'unknown'}", "no trace client for this chain"
    if not root:
        return "out_of_scope_no_victim_root", "no root address to trace from; attacker-only row"
    if not str(row.get("stated_time_or_block") or "").strip():
        return "eligible_day_level_window", "window is a day, not a block range; needs block resolution"
    return "eligible_exact_window", ""


def plan(rows: list[dict]) -> dict:
    buckets: dict[str, list[str]] = {}
    for row in rows:
        bucket, why = classify(row)
        buckets.setdefault(bucket, []).append(str(row.get("case_id") or row.get("name") or "?"))
    eligible = sum(len(ids) for name, ids in buckets.items() if name.startswith("eligible"))
    return {
        "rows": len(rows),
        "eligible": eligible,
        "buckets": {name: {"count": len(ids), "cases": ids[:10]} for name, ids in sorted(buckets.items())},
    }


def enable_shadow_tron() -> None:
    """Let the harness score a TRON case without the product ever ranking it.

    The pipeline asks ranking_supported(chain) whether to build a model ranking
    at all, and the answer for TRON is no - the product stays rank-free there. For
    measurement the harness needs the ordering anyway, so it answers yes inside
    this process only: the payload it builds is scored here and written to the
    branch artifact, never served to a buyer.
    """

    from app.services import pipeline as pipeline_module
    from app.services.ml import engine as engine_module

    # Two places ask the question: the pipeline decides whether to build a
    # ranking at all, and the engine refuses the chain itself. Patching only the
    # first left TRON unranked and the shadow measured nothing.
    pipeline_module.ranking_supported = lambda chain: True
    engine_module.ranking_supported = lambda chain: True


# Why the attacker never entered the trace, where it has been established by hand
# against the chain. An empty entry means not yet established, not "the model".
ABSENCE_CAUSES = {
    "rekt:makina-rekt": "root wrong: the corpus root is the exploited contract, not the wallet that moved the funds",
    "rekt:thorchain3": "window or asset class: no transfer touching the root in the stated block or 6,000 blocks after it",
}

# One public endpoint per chain, so a case can be resolved and traced on the chain
# it was published on rather than only on Ethereum. Each row records which one
# answered.
CHAIN_RPC = {
    "ethereum": "https://ethereum-rpc.publicnode.com",
    "bsc": "https://bsc-rpc.publicnode.com",
    "polygon": "https://polygon-bor-rpc.publicnode.com",
    "arbitrum": "https://arbitrum-one-rpc.publicnode.com",
    "avalanche": "https://avalanche-c-chain-rpc.publicnode.com",
    "optimism": "https://mainnet.optimism.io",
}
CHAIN_RPC_ENV = {
    "ethereum": "ETHEREUM_RPC_URL",
    "bsc": "BSC_RPC_URL",
    "polygon": "POLYGON_RPC_URL",
    "arbitrum": "ARBITRUM_RPC_URL",
    "avalanche": "AVALANCHE_RPC_URL",
    "optimism": "OPTIMISM_RPC_URL",
}

EXACT_WINDOW_BLOCKS = 200
PACE_SECONDS = 1.5


def corpus_to_case(row: dict, *, rpc_url: str, walk_url: str = "") -> tuple[dict | None, str]:
    """One corpus row as a case the runner can take, or the reason it cannot.

    A stated block is used as given and the window runs forward from it, because
    that is where the write-up says the theft happened. A day-level window is
    resolved against the chain. A chain with no endpoint configured is not guessed
    at: it is refused by name.
    """

    chain = str(row.get("chain") or "").strip().lower()
    root = str(row.get("victim_root_address") or "").strip()
    block = stated_block(row)
    moment = stated_moment(row)
    if block is None and moment and chain == "ethereum":
        block = block_at(rpc_url, moment)
    policy: dict = {}
    if chain == "tron" and block is None:
        client = _tron_client()
        if moment:
            block = tron_block_at(client, moment)
        else:
            day_start = tron_block_at(client, str(row.get("window_start_utc") or ""))
            day_end = tron_block_at(client, str(row.get("window_end_utc") or "")) if row.get("window_end_utc") else day_start + 28_800
            activity = tron_find_root_activity(client, root, day_start, day_end)
            policy = {
                "kind": "whole day walked on TRON, first root transfer",
                "day_start_block": day_start,
                "day_end_block": day_end,
                "chunks_read": activity["chunks_read"],
                "day_covered": activity["covered"],
            }
            if activity["first_block"] is None:
                return None, (f"no evidence in window: the root shows no token transfer anywhere in the "
                              f"TRON incident day ({day_start}-{day_end}, {activity['chunks_read']} chunks read)")
            start = activity["first_block"]
            end = start + EXACT_WINDOW_BLOCKS
            return {
                "id": str(row.get("case_id")),
                "chain": chain,
                "root": root,
                "from_block": int(start),
                "to_block": int(end),
                "depth": 2,
                "known_bad": [{"address": str(row.get("attacker_address") or "").strip(), "what": "named attacker",
                               "source": str(row.get("source_url") or "")}],
                "source": str(row.get("source_url") or ""),
                "attribution_confidence": str(row.get("attribution_confidence") or ""),
                "shadow": True,
                "window_source": "day walked to the root's first TRON transfer",
                "window_policy": policy,
                "root_is_contract": None,
            }, ""
    if block is None:
        chain_url = CHAIN_RPC.get(chain, "")
        if not chain_url:
            return None, f"day-level window on {chain}: no block resolution configured for this chain"
        day_start = block_at(chain_url, str(row.get("window_start_utc") or ""))
        day_end = block_at(chain_url, str(row.get("window_end_utc") or ""))
        if day_end <= day_start:
            day_end = day_start + 7_200
        # The day walk can read through a different provider from the one the
        # analyzer uses: Etherscan serves a range query that the public RPCs
        # refuse, and the analyzer still needs a real RPC of its own.
        activity = find_root_activity(walk_url or rpc_url, root, day_start, day_end)
        policy = {
            "kind": "whole day walked, first root transfer",
            "day_start_block": day_start,
            "day_end_block": day_end,
            "chunks_read": activity["chunks_read"],
            "day_covered": activity["covered"],
            "refusal": activity["reason"],
        }
        if activity["first_block"] is None:
            # A walk the provider cut short is not a day with no activity in it.
            # Reporting a refusal as "no evidence" would turn our own failed read
            # into a finding about the wallet, which is the mistake this harness
            # exists to catch.
            if not activity["covered"]:
                return None, (f"window not covered: {activity['reason'] or 'the provider refused a chunk'} "
                              f"after {activity['chunks_read']} chunk(s), so the day was not read")
            return None, ("no evidence in window: the root shows no token transfer anywhere in the "
                          f"incident day ({day_start}-{day_end}, {activity['chunks_read']} chunks read)")
        start = activity["first_block"]
        end = start + EXACT_WINDOW_BLOCKS
    else:
        start, end = block, block + EXACT_WINDOW_BLOCKS
    named = [{"address": str(row.get("attacker_address") or "").strip(), "what": "named attacker",
              "source": str(row.get("source_url") or "")}]
    for extra in str(row.get("other_named_attacker_addresses") or "").split(";"):
        address = extra.strip()
        if address:
            named.append({"address": address, "what": "also named", "source": str(row.get("source_url") or "")})
    return {
        "id": str(row.get("case_id")),
        "chain": chain,
        "root": root,
        "from_block": int(start),
        "to_block": int(end),
        "depth": 2,
        "known_bad": [entry for entry in named if entry["address"]],
        "source": str(row.get("source_url") or ""),
        "attribution_confidence": str(row.get("attribution_confidence") or ""),
        "shadow": chain == "tron",
        "root_is_contract": root_is_contract(walk_url or rpc_url, root, int(start)),
        "window_source": "stated block" if block is not None else "day walked to the root's first transfer",
        "window_policy": policy,
    }, ""


def _etherscan_logs(params: dict, key: str, tries: int = 4) -> dict:
    """eth_getLogs through Etherscan's free logs module, shaped like an RPC answer.

    The public RPCs refuse a day-wide log read - 403 after one chunk on two of
    them, "rpc_call_failed" on a third - and the product's Blockscout chain reads
    one address's history, not a block range. Etherscan answers the range
    question on its free tier, so the harness asks it the same question in the
    same shape and the walk does not care which answered.
    """

    import time as _time
    import urllib.parse
    import urllib.request

    query = {
        "chainid": "1",
        "module": "logs",
        "action": "getLogs",
        "fromBlock": str(int(params["fromBlock"], 16)),
        "toBlock": str(int(params["toBlock"], 16)),
        "apikey": key,
    }
    if params.get("address"):
        query["address"] = params["address"]
    topics = list(params.get("topics") or [])
    for index, topic in enumerate(topics[:4]):
        if topic:
            query[f"topic{index}"] = topic
    url = "https://api.etherscan.io/v2/api?" + urllib.parse.urlencode(query)
    last: dict = {"error": {"message": "unreachable"}}
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url), timeout=30) as response:
                payload = json.loads(response.read())
        except Exception as exc:
            last = {"error": {"message": f"{type(exc).__name__}: {exc}"}}
            _time.sleep(1.5 * (attempt + 1))
            continue
        status = str(payload.get("status", ""))
        message = str(payload.get("message") or "")
        if status == "1":
            return {"result": payload.get("result") or []}
        if "no logs" in message.lower() or "no records" in message.lower():
            # An answer of "nothing here" is an answer, not a refusal.
            return {"result": []}
        if "rate" in message.lower() or "too many" in message.lower():
            last = {"error": {"message": message}}
            _time.sleep(2.0 * (attempt + 1))
            continue
        return {"error": {"message": message or str(payload.get("result"))[:120]}}
    return last


def _rpc(url: str, method: str, params: list, *, tries: int = 4) -> dict:
    """One read, retried through a rate limit instead of being read as empty.

    A provider that answers "too many requests" has told us nothing about the
    chain. Treated as an empty result it would look like a wallet with no
    activity, which is the exact mistake this harness exists to avoid.
    """

    import time as _time
    import urllib.request

    if url.startswith("etherscan"):
        key = os.getenv("ETHERSCAN_API_KEY", "").strip()
        if not key:
            return {"error": {"message": "no ETHERSCAN_API_KEY in the environment"}}
        if method == "eth_getLogs":
            return _etherscan_logs(params[0], key, tries=tries)
        # Everything else in this mode is unresolved: the analyzer's own client
        # still needs a real RPC, so an etherscan:// url is for the day walk only.
        # Pointing the whole run at it fails before the walk with
        # RpcConnectionError, which is why the walk override has to be separate
        # from the settings the analyzer reads.
        return {"error": {"message": f"etherscan mode cannot answer {method}"}}

    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    last: dict = {"error": {"message": "unreachable"}}
    for attempt in range(tries):
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                result = json.loads(response.read())
        except Exception as exc:  # a network refusal is not an empty answer
            last = {"error": {"message": f"{type(exc).__name__}: {exc}"}}
            _time.sleep(1.5 * (attempt + 1))
            continue
        error = result.get("error") or {}
        message = str(error.get("message") or "").lower()
        if "rate" in message or "too many" in message or error.get("code") == -32200:
            last = result
            _time.sleep(2.0 * (attempt + 1))
            continue
        return result
    return last


def block_at(url: str, moment: str, *, low: int = 1, high: int | None = None) -> int:
    """The first block at or after a UTC date, resolved against the chain itself.

    A day-level window is a published fact, not a licence to widen: this turns the
    published day into the blocks it covers and leaves the reading limits to the
    pipeline, which refuses and says so when the window is too big for a trace.
    """

    from datetime import datetime, timezone

    stamp = moment.strip()
    # The time matters: truncating to the date put Phemex's 11:49 UTC drain 3,540
    # blocks before the window that was supposed to contain it, and the attacker
    # then read as absent from the trace when the window was simply early.
    when = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    target = int(when.timestamp())
    if high is None:
        high = int(_rpc(url, "eth_blockNumber", []).get("result", "0x0"), 16)
    while low < high:
        mid = (low + high) // 2
        block = _rpc(url, "eth_getBlockByNumber", [hex(mid), False]).get("result") or {}
        if int(block.get("timestamp", "0x0"), 16) < target:
            low = mid + 1
        else:
            high = mid
    return low


def stated_moment(row: dict) -> str:
    """The UTC moment a row states, as an ISO date-time, or an empty string.

    A write-up that gives "1/23/2025 11:49 AM UTC" has given a moment, not a
    block, and treating it as a day is what made Phemex a 7,166-block window the
    trace could not read. The moment is resolved to a block instead.
    """

    text = str(row.get("stated_time_or_block") or "").strip()
    if not text or text.lower().startswith("block"):
        return ""
    from datetime import datetime

    for pattern in ("%m/%d/%Y %I:%M %p %Z", "%m/%d/%Y %H:%M %Z", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M", "%Y-%m-%d %H:%M"):
        try:
            moment = datetime.strptime(text.replace(" UTC", " UTC"), pattern)
        except ValueError:
            continue
        return moment.strftime("%Y-%m-%dT%H:%M:%S")
    return ""


TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def _topic_for(address: str) -> str:
    return "0x" + "0" * 24 + address[2:].lower()


def find_root_activity(url: str, root: str, start: int, end: int, *, step: int = 500) -> dict:
    """The first block in a day where the root moved or received a token.

    A day-level window is 7,166 blocks on Ethereum, which one trace cannot read.
    Rather than reading a fixed slice and hoping the drain is inside it, this
    walks the whole day in bounded chunks, address-filtered, and stops at the
    first block the root appears in. If the root never appears, the case has no
    evidence in the window and is counted as neither a hit nor a miss.
    """

    from_topic = [TRANSFER_TOPIC, _topic_for(root), None]
    to_topic = [TRANSFER_TOPIC, None, _topic_for(root)]
    chunks = 0
    for block in range(int(start), int(end) + 1, step):
        chunks += 1
        if chunks > 1 and PACE_SECONDS:
            # Two reads per chunk, fifteen chunks a day: without a pause the
            # provider throttles the log method and the walk reads as a day with
            # no activity. Slower and right beats fast and empty.
            import time as _time

            _time.sleep(PACE_SECONDS)
        firsts: list[int] = []
        for topics in (from_topic, to_topic):
            result = _rpc(url, "eth_getLogs", [{
                "fromBlock": hex(block), "toBlock": hex(min(block + step - 1, int(end))), "topics": topics,
            }])
            if result.get("error"):
                # A refused read is not an empty one: the day is not covered.
                return {"first_block": None, "chunks_read": chunks, "covered": False,
                        "reason": f"provider refused a chunk at {block}: {str(result['error'].get('message'))[:80]}"}
            for log in result.get("result") or []:
                firsts.append(int(log.get("blockNumber", "0x0"), 16))
        if firsts:
            return {"first_block": min(firsts), "chunks_read": chunks, "covered": True, "reason": ""}
    if chunks == 0:
        # A window that resolved to nothing was never read. Returning "covered"
        # here reported a reader that answered nothing as a day with no activity,
        # which is how an etherscan run that could not resolve a block produced a
        # row saying the root's window was empty.
        return {"first_block": None, "chunks_read": 0, "covered": False,
                "reason": "the window resolved to no blocks, so the day was never read"}
    return {"first_block": None, "chunks_read": chunks, "covered": True, "reason": ""}


def _tron_client():
    """The product's own TRON client, so the harness reads what the product reads."""

    from app.core.config import Settings
    from app.services.tron_client import TronClient

    settings = Settings()
    return TronClient(settings, api_url=settings.tron_api_url)


def tron_block_at(client, moment: str) -> int:
    """The first TRON block at or after a UTC moment, resolved against the chain."""

    from datetime import datetime, timezone

    target = int(datetime.fromisoformat(moment.strip()).replace(tzinfo=timezone.utc).timestamp())
    low, high = 1, int(client.resolve_block_range(1, "latest")[1])
    while low < high:
        mid = (low + high) // 2
        if client.get_block_timestamp(mid) < target:
            low = mid + 1
        else:
            high = mid
    return low


def tron_find_root_activity(client, root: str, start: int, end: int, *, step: int = 2000) -> dict:
    """The first TRON block in a day where the root moved or received a token."""

    chunks = 0
    for block in range(int(start), int(end) + 1, step):
        chunks += 1
        for log in client.get_transfer_logs_for_participant(root, block, min(block + step - 1, int(end))):
            number = log.get("blockNumber")
            if number is not None:
                return {"first_block": int(number), "chunks_read": chunks, "covered": True, "reason": ""}
    return {"first_block": None, "chunks_read": chunks, "covered": True, "reason": ""}


def root_is_contract(url: str, address: str, block: int) -> bool | None:
    """Whether the row's victim root is a contract, which changes what a trace can see.

    A vault, a helper contract or an exploited contract is not a wallet: it has no
    outgoing wallet transfers to walk, and the value leaves inside the exploit
    transaction itself. A case like that reads as "no transfers from this wallet"
    if the shape is not named.
    """

    if not address:
        return None
    try:
        code = _rpc(url, "eth_getCode", [address, hex(int(block))]).get("result")
    except Exception:  # a read that fails is unknown, not a guess
        return None
    if not isinstance(code, str):
        return None
    return code not in ("0x", "0x0", "")


def stated_block(row: dict) -> int | None:
    """The block a row states, when it states one rather than a time."""

    text = str(row.get("stated_time_or_block") or "").strip().lower()
    if text.startswith("block"):
        digits = "".join(ch for ch in text if ch.isdigit())
        return int(digits) if digits else None
    return None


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
    # A wallet that received value and did nothing else is listed as a recipient
    # with no score, by design: every wallet in that shape carries the same
    # features, so a number on it would be a number on all of them. A case whose
    # attacker sits there has not been ranked low, it has not been ranked at all,
    # and the two must not be reported as the same thing.
    recipients = {str(entry.get("address", "")).lower(): entry for entry in row.get("recipients") or []}
    in_recipients = [address for address in named if address in recipients]
    scores = [round(float(entry.get("score") or 0.0), 6) for entry in order]
    tie_max = max((scores.count(value) for value in set(scores)), default=0)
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
        "attacker_rank_is_one": best_rank == 1,
        "in_top_25": bool(best_rank is not None and best_rank <= 25),
        "ranking_kind": row.get("ranking_kind", "none"),
        "ranking_note": row.get("ranking_note", ""),
        "tie_size_largest": tie_max,
        "absence_cause": ABSENCE_CAUSES.get(str(case.get("id")), "") if not (
            any(bool(hit.get("in_graph")) for hit in row.get("known_bad") or [])
        ) else "",
        "attacker_in_graph": any(bool(hit.get("in_graph")) for hit in row.get("known_bad") or []),
        "attacker_is_exit_hop": any(bool(hit.get("is_exit_hop")) for hit in row.get("known_bad") or []),
        "attacker_in_recipients": bool(in_recipients),
        "recipients_total": int(row.get("recipients_total") or 0),
        "attacker_amount_rank_among_recipients": (
            next((index + 1 for index, entry in enumerate(row.get("recipients") or [])
                  if str(entry.get("address", "")).lower() in in_recipients), None)
        ),
        "ranked_rows": len(order),
        "reason": explanation,
        "exit_hop_is_attacker": any(
            str(hit.get("address", "")).lower() == str(row.get("exit_hop") or "").lower() for hit in row.get("known_bad", [])
        ),
        "confidence": str(case.get("attribution_confidence") or ""),
        "chain": str(case.get("chain") or ""),
        "shadow": bool(case.get("shadow")),
        # Which endpoint answered this case. A rate is only as good as the reads
        # behind it, and a second provider changes what a row means.
        "read_provider": case.get("read_provider", ""),
        "walk_endpoint": case.get("walk_endpoint", ""),
        "coverage": row.get("coverage"),
        "root_is_contract": case.get("root_is_contract"),
        "held_out": not leaked,
        "attacker_in_training": leaked,
        "error": row.get("error"),
    }


def _rate(rows: list[dict], key: str) -> dict:
    """A count, its denominator, and the rate - never the rate alone."""

    hits = sum(1 for row in rows if row[key])
    return {"hits": hits, "out_of": len(rows), "rate": round(hits / len(rows), 4) if rows else None}


def summarise(scored: list[dict]) -> dict:
    """The number, and the denominators it is a number of."""

    ran = [row for row in scored if not row["error"]]
    held_out = [row for row in ran if row["held_out"]]
    ranked = [row for row in held_out if row["ranked_rows"] > 0]
    top5_held_out = sum(1 for row in held_out if row["in_top_5"])
    top5_ranked = sum(1 for row in ranked if row["in_top_5"])
    return {
        "top5_on_held_out": _rate(held_out, "in_top_5"),
        "top1_on_held_out": _rate(held_out, "attacker_rank_is_one") if held_out else {"hits": 0, "out_of": 0, "rate": None},
        "by_confidence": {
            level: {
                "top5": _rate([row for row in held_out if row["confidence"] == level], "in_top_5"),
                "top1": _rate([row for row in held_out if row["confidence"] == level], "attacker_rank_is_one"),
            }
            for level in ("high", "medium")
        },
        "by_chain": {
            chain: _rate([row for row in held_out if row["chain"] == chain], "in_top_5")
            for chain in sorted({row["chain"] for row in held_out})
        },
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


def _refusal_rule(why: str) -> str:
    """Which rule stopped a case, in one name.

    These are corpus-side refusals. A root that no transfer touches in the whole
    window is not a victim, it is a contract, a vault or a protocol key, and
    ranking its empty graph is the lie this gate exists to stop.
    """

    if why.startswith("no evidence in window"):
        return "root_untouched_in_window"
    if why.startswith("window not covered"):
        return "provider_refused_the_read"
    if "half case" in why:
        return "half_case"
    return "unclassified"


def split_rates(held: list[dict], skipped: list[dict]) -> dict:
    """The bar is answered by the model-side line only, so the two halves stay apart.

    A single rate that mixes them argues about the wrong half: a case whose root
    was wrong, or whose window held nothing, says nothing about the ranking, and
    a case whose window a provider refused to serve was never measured at all.
    """

    could_rank = [row for row in held if row["attacker_in_graph"]]
    hits = sum(1 for row in could_rank if row["in_top_5"])
    absent = [row["id"] for row in held if not row["attacker_in_graph"]]
    no_evidence = [e["id"] for e in skipped if e["why"].startswith("no evidence in window")]
    unreadable = [e["id"] for e in skipped if e["why"].startswith("window not covered")]
    return {
        "model_side": {
            "what": "the attacker reached the graph, so the ranking was asked a question",
            "cases": len(could_rank),
            "top5_hits": hits,
            "rate": round(hits / len(could_rank), 4) if could_rank else None,
            "answered_by": [row["id"] for row in could_rank],
        },
        "corpus_side": {
            "what": "the case failed before the model was asked anything",
            "attacker_absent": len(absent),
            "no_evidence_in_window": len(no_evidence),
            "cases": len(absent) + len(no_evidence),
            "cases_absent": absent,
            "cases_no_evidence": no_evidence,
        },
        "not_measured": {
            "what": "a refused read is a missing measurement, never a quiet day",
            "window_not_covered": len(unreadable),
            "cases": unreadable,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=CASES_PATH)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--rpc-url", default="https://eth.drpc.org")
    parser.add_argument("--walk-url", default="",
                        help="read the day through this endpoint while the analyzer keeps --rpc-url; "
                             "etherscan://1 asks Etherscan's free logs module")
    parser.add_argument("--widen", type=int, default=25)
    parser.add_argument("--log-budget", type=int, default=5_000)
    parser.add_argument("--address-budget", type=int, default=400)
    parser.add_argument("--estimate-seconds", type=int, default=900,
                        help="the trace-size estimate's own allowance; a published window is larger than a demo one")
    parser.add_argument("--analysis-timeout", type=int, default=900)
    parser.add_argument("--validate", action="store_true", help="check the corpus and stop")
    parser.add_argument("--shadow-tron", action="store_true", default=True,
                        help="score TRON cases for measurement only; nothing is rendered")
    parser.add_argument("--no-shadow-tron", dest="shadow_tron", action="store_false")
    parser.add_argument("--plan", action="store_true",
                        help="report which corpus rows are eligible and why the rest are not, and stop")
    parser.add_argument("--from-results", type=Path, help="score an existing results file")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)

    # Before anything runs: the labelled-corpus path returns from its own branch,
    # so a shadow switch set later never applied and TRON measured nothing while
    # looking like it had run.
    if args.shadow_tron:
        enable_shadow_tron()

    payload = json.loads(Path(args.corpus).read_text())
    cases = payload["cases"] if isinstance(payload, dict) else payload
    trained = training_addresses()
    if isinstance(cases, list) and cases and "case_id" in cases[0]:
        print(json.dumps(plan(cases), indent=1))
        if args.plan or args.validate:
            return 0
        selected = [row for row in cases
                    if args.all or str(row.get("case_id")) in args.case]
        if not selected:
            parser.error("name a case with --case, or --all")
        built: list[dict] = []
        skipped: list[dict] = []
        for row in selected:
            bucket, why = classify(row)
            if not bucket.startswith("eligible"):
                skipped.append({"id": row.get("case_id"), "bucket": bucket, "why": why})
                continue
            case, problem = corpus_to_case(row, rpc_url=args.rpc_url, walk_url=args.walk_url)
            if case is None:
                skipped.append({"id": row.get("case_id"), "bucket": bucket, "why": problem})
                continue
            chain_name = str(case.get("chain") or "ethereum")
            # The endpoint the walk actually uses wins: --rpc-url is what the
            # trace is given, so a row that names the chain default instead
            # reports a provider that may never have been asked.
            endpoint = args.rpc_url or CHAIN_RPC.get(chain_name, "")
            env_name = CHAIN_RPC_ENV.get(chain_name)
            if env_name and endpoint:
                os.environ[env_name] = endpoint
            if (endpoint or "").startswith("etherscan"):
                # The reader is a REST module, not an RPC host: naming it after
                # the path segment would report a provider called "1".
                case["read_provider"] = "etherscan"
            else:
                case["read_provider"] = (endpoint or "").split("//")[-1].split("/")[0] or endpoint
            case["walk_endpoint"] = endpoint
            case["chain_endpoint"] = CHAIN_RPC.get(chain_name, "")
            built.append(case)
        rows: dict[str, dict] = {}
        for case in built:
            window = case["to_block"] - case["from_block"] + 1
            rows[case["id"]] = run_case(case, rpc_url=args.rpc_url, native_root=True, widen=args.widen,
                                        estimate_seconds=args.estimate_seconds,
                                        analysis_timeout=args.analysis_timeout,
                                        log_budget=args.log_budget,
                                        address_budget=args.address_budget,
                                        contract_blocks=max(window, 200))
        scored = [score_case(rows[case["id"]], case, trained) for case in built if case["id"] in rows]
        summary = summarise(scored)
        summary["skipped"] = skipped
        held = [row for row in scored if row["held_out"]]
        summary["buckets"] = {
            "exit_hop_is_the_attacker": [row["id"] for row in held if row["attacker_is_exit_hop"]],
            "ranking_hit_top5": [row["id"] for row in held if row["in_top_5"]],
            "exit_hop_but_not_ranked": [
                row["id"] for row in held if row["attacker_is_exit_hop"] and not row["in_top_5"]
            ],
            "in_graph_not_ranked": [
                row["id"] for row in held
                if row["attacker_in_graph"] and not row["attacker_is_exit_hop"] and not row["in_top_5"]
            ],
            "attacker_absent": [
                {"id": row["id"], "cause": row["absence_cause"] or "not yet established"}
                for row in held if not row["attacker_in_graph"]
            ],
        }
        summary["tie_sizes"] = sorted(row["tie_size_largest"] for row in held)
        summary["windows_not_covered"] = [
            entry["id"] for entry in skipped if entry["why"].startswith("window not covered")
        ]
        summary["no_evidence_in_window"] = [
            entry["id"] for entry in skipped if entry["why"].startswith("no evidence in window")
        ]
        summary["no_evidence_count"] = len(summary["no_evidence_in_window"])
        summary["rates"] = split_rates(held, skipped)
        # A refused case is a real result, not a missing one: the row says which
        # rule refused it, so the reason survives into any table built from this.
        summary["refusals"] = [
            {
                "id": entry["id"],
                "rule": _refusal_rule(entry["why"]),
                "reason": entry["why"],
            }
            for entry in skipped
        ]
        out = {"summary": summary, "cases": scored, "rejected": []}
        if args.json:
            Path(args.json).write_text(json.dumps(out, indent=1))
        print(json.dumps(out, indent=1))
        return 0
    accepted, rejected = validate_corpus(cases)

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
            # A published window is longer than the deployed contract-root cap,
            # and the harness is measuring the model on the window the case was
            # published with, not on the first 200 blocks of it.
            window = int(case["to_block"]) - int(case["from_block"]) + 1
            row = run_case(case, rpc_url=args.rpc_url, native_root=True, widen=args.widen,
                           estimate_seconds=args.estimate_seconds,
                           analysis_timeout=args.analysis_timeout, log_budget=args.log_budget,
                           address_budget=args.address_budget,
                           contract_blocks=max(window, 200))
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
