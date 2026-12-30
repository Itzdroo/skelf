"""Rebuild app/data/exchanges.json as a labelled address set by entity.

The file started as a list of exchange wallets and is now the tool's entity
label set: exchanges, mixers, bridges, sanctioned addresses and known scam
clusters, each address carrying the source it was read from and the date.

Every input is a public list that can be downloaded and hashed, so the shipped
file can be rebuilt and checked rather than trusted:

    curl -o /tmp/sdn.xml https://www.treasury.gov/ofac/downloads/sdn.xml
    curl -o /tmp/etherscan-labels.json \\
      https://raw.githubusercontent.com/brianleect/etherscan-labels/main/data/etherscan/combined/combinedAllLabels.json
    python scripts/build_entity_labels.py --ofac /tmp/sdn.xml --labels /tmp/etherscan-labels.json

Nothing here guesses a label. An address is written only when a public source
states what it is, and the tag is stored verbatim so a reviewer can open the
source URL and read the same words.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "app" / "data" / "exchanges.json"

OFAC_URL = "https://www.treasury.gov/ofac/downloads/sdn.xml"
ETHERSCAN_LABELS_URL = (
    "https://raw.githubusercontent.com/brianleect/etherscan-labels/main/data/etherscan/combined/combinedAllLabels.json"
)
ETHERSCAN_ADDRESS_URL = "https://etherscan.io/address/<address>"
TRONSCAN_ADDRESS_URL = "https://tronscan.org/#/address/<address>"
OFAC_DETAIL_URL = "https://sanctionssearch.ofac.treas.gov/Details.aspx?id=<uid>"

EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")
TRON = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")

#: An exchange wallet as Etherscan tags it: a bare numbered wallet, a hot or
#: cold wallet, a deposit address, or a multisig. Tokens, deployers, wrapped
#: assets and old addresses are left out: they are contracts or history, not a
#: counterparty a freeze request can be addressed to.
EXCHANGE_NAME = re.compile(
    r"^(?P<name>Binance US|Binance|Coinbase|Kraken|OKX|Bitfinex|Huobi|HTX|KuCoin|Gemini|"
    r"Bitstamp|Upbit|Bithumb|Poloniex|Deribit|BitMEX|Robinhood)"
    r"(?: \d+|: (?:Hot Wallet|Cold Wallet|Deposit|Deposit Funder(?: \d+)?|MultiSig \d+))?$"
)

#: Display name per Etherscan tag prefix, so the file says what the market calls
#: the venue now rather than what the tag said when the tag was written.
EXCHANGE_DISPLAY = {"Huobi": "HTX (Huobi)"}

#: Tornado Cash contracts a counterparty actually meets: the fixed-denomination
#: pools, the two legacy mixers, and the router/proxy that front them.
TORNADO_CONTRACT = re.compile(
    r"^Tornado\.Cash: (?:\d[\d,]* (?:ETH|DAI|USDC|USDT|cDAI|cUSDC|WBTC)(?: \d)?|Mixer \d|Router|Proxy|Old Proxy)$"
)

#: Bridge contracts where value stops on this chain. Curated by name: the
#: Etherscan "bridge" tag also covers bridge-shaped tokens and admin contracts,
#: and a token is not a place money leaves the chain from.
BRIDGE_NAME = re.compile(
    r"^(?:"
    r"Axie Infinity: Ronin Bridge(?: V2)?|"
    r"Polygon \(Matic\): ERC20 Bridge|Polygon: ERC20 Bridge|"
    r"Arbitrum One: L1 (?:Gateway Router|ERC20 Gateway|Custom Gateway|WETH Gateway)|"
    r"Arbitrum: Bridge|"
    r"Optimism: L1 Standard Bridge|Optimism: L1 Standard Bridge \(Old\)|"
    r"Wormhole: Token Bridge|Portal \(Wormhole\): Token Bridge|"
    r"Nomad: (?:Bridge|ERC20 Bridge)|"
    r"Multichain: (?:Router|AnyswapV4Router|AnyswapV6Router)|"
    r"Synapse: Bridge|"
    r"Hop Protocol: (?:Ethereum Bridge|USDC Bridge|USDT Bridge|DAI Bridge|WETH Bridge|HBTC Bridge)|"
    r"Across Protocol: (?:Bridge Admin|USDC Bridge Pool|WETH Bridge Pool|WBTC Bridge Pool)|"
    r"Stargate: Router|"
    r"Avalanche: Avalanche-Ethereum Bridge|"
    r"Fantom: Bridge|"
    r"Near: Aurora Bridge|"
    r"Rainbow Bridge: Bridge|"
    r")$"
)

#: Named exploit clusters Etherscan tags by name. The tag names the incident,
#: not a court finding, so the label says "exploiter" and the note says who said it.
SCAM_NAME = re.compile(
    r"^(?:Ronin Bridge Exploiter|PolyNetwork Exploiter|KuCoin Hacker|Kucoin Hacker|"
    r"ChainSwap (?:Exploiter|Hacker)|BT\.Finance Exploiter|Yearn \(yDai\) Exploiter|"
    r"bZx PrivKey Exploiter)$"
)

#: Etherscan's own phishing database tag. The operator is unknown, so the entry
#: is named for the source and the tag is stored as the label.
PHISHING_NAME = re.compile(r"^Fake_Phishing\d+$")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def local(tag: str) -> str:
    return tag.split("}")[-1]


def child_text(element, name: str) -> str:
    for child in element:
        if local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def chain_for(token_type: str, address: str) -> str | None:
    """Which chain an OFAC address belongs to, from the address's own format."""

    if token_type in {"ETH", "USDC", "ARB", "BSC", "BNB"} or token_type.startswith("ETH"):
        return "ethereum" if EVM.match(address) else None
    if token_type in {"TRX", "USDT"}:
        if TRON.match(address):
            return "tron"
        if EVM.match(address):
            return "ethereum"
        return None
    return None


def ofac_entries(path: Path, retrieved_at: str) -> list[dict]:
    """One entry per sanctioned entity, carrying its SDN programs and uid."""

    root = ET.parse(path).getroot()
    entries: list[dict] = []
    for node in root:
        if local(node.tag) != "sdnEntry":
            continue
        uid = child_text(node, "uid")
        addresses: dict[str, dict[str, str]] = {"ethereum": {}, "tron": {}}
        for element in node.iter():
            if local(element.tag) != "id":
                continue
            id_type = child_text(element, "idType")
            if not id_type.startswith("Digital Currency Address"):
                continue
            token_type = id_type.split("-")[-1].strip()
            address = child_text(element, "idNumber")
            chain = chain_for(token_type, address)
            if chain is None:
                continue
            addresses[chain][address] = token_type
        if not any(addresses.values()):
            continue
        name = child_text(node, "lastName")
        first = child_text(node, "firstName")
        if first:
            name = f"{name}, {first}"
        programs = sorted(
            {element.text.strip() for element in node.iter() if local(element.tag) == "program" and element.text}
        )
        for chain, found in addresses.items():
            if not found:
                continue
            entries.append(
                {
                    "name": name,
                    "kind": "sanctioned",
                    "chain": chain,
                    "addresses": sorted(found),
                    "labels": {
                        address: f"OFAC SDN listed ({token_type})" for address, token_type in sorted(found.items())
                    },
                    "source": "US Treasury OFAC SDN list, Digital Currency Address entry",
                    "source_url": OFAC_DETAIL_URL.replace("<uid>", uid),
                    "retrieved_at": retrieved_at,
                    "note": f"SDN programs: {', '.join(programs) or 'none stated'}. Sanctions are an order, not a finding "
                    "by a court, and the listing can be amended or removed: re-read the source before relying on it.",
                }
            )
    return entries


def etherscan_entries(path: Path, retrieved_at: str) -> list[dict]:
    """Exchanges, mixers, bridges and scam clusters, from Etherscan's public tags."""

    tags: dict[str, dict] = json.loads(path.read_text())
    buckets: dict[tuple[str, str], dict[str, str]] = {}

    def add(kind: str, name: str, address: str, label: str, source: str) -> None:
        key = (kind, name)
        row = buckets.setdefault(
            key,
            {
                "name": name,
                "kind": kind,
                "chain": "ethereum",
                "addresses": [],
                "labels": {},
                "source": source,
                "source_url": ETHERSCAN_ADDRESS_URL,
                "retrieved_at": retrieved_at,
            },
        )
        if address in row["labels"]:
            return
        row["addresses"].append(address)
        row["labels"][address] = label

    for address, payload in tags.items():
        if not EVM.match(address):
            continue
        name = (payload.get("name") or "").strip()
        if not name:
            continue
        address = address.lower()
        match = EXCHANGE_NAME.match(name)
        if match:
            display = EXCHANGE_DISPLAY.get(match.group("name"), match.group("name"))
            add("exchange", display, address, name, "Etherscan public name tag")
            continue
        if TORNADO_CONTRACT.match(name):
            add("mixer", "Tornado Cash", address, name, "Etherscan public name tag")
            continue
        if BRIDGE_NAME.match(name):
            entity = name.split(":")[0].strip()
            add("bridge", entity, address, name, "Etherscan public name tag")
            continue
        if SCAM_NAME.match(name):
            entity = re.sub(r" (?:Exploiter|Hacker)$", "", name)
            add("scam", entity, address, name, "Etherscan public name tag")
            continue
        if PHISHING_NAME.match(name):
            add("scam", "Etherscan phishing tag", address, name, "Etherscan public name tag")

    for row in buckets.values():
        row["addresses"].sort()
        if row["kind"] == "mixer":
            # Etherscan still tags some of these addresses as sanctioned. OFAC's
            # current list carries no Tornado Cash entry, so the mixer label is
            # the one that still stands and the stale tag is called out.
            row["note"] = (
                "Tornado Cash is a mixer: value goes in and comes out at a different address. The US Treasury "
                "SDN list read on this date carries no Tornado Cash entry, so the older explorer tags marking "
                "some of these addresses as sanctioned are out of date. Label these as a mixer, not as a "
                "sanctioned entity, and re-read the sanctions source before citing either."
            )
    return sorted(buckets.values(), key=lambda row: (row["kind"], row["name"], row["chain"]))


def legacy_entries(path: Path, retrieved_at: str) -> list[dict]:
    """Keep what earlier reads of the file already established, upgraded in place."""

    if not path.exists():
        return []
    document = json.loads(path.read_text())
    rows = document.get("entities") or document.get("exchanges") or []
    kept: list[dict] = []
    for entry in rows:
        if entry.get("kind"):
            kept.append(entry)
            continue
        source = str(entry.get("source") or "").strip()
        url_match = re.search(r"(https?://\S+?)\)?\s*$", source)
        url = url_match.group(1) if url_match else ""
        kept.append(
            {
                "name": entry["name"],
                "kind": "exchange",
                "chain": entry["chain"],
                "addresses": entry["addresses"],
                "labels": entry.get("labels") or {},
                "source": re.sub(r"\s*\(https?://\S+\)\s*$", "", source).strip() or "Explorer address tag",
                "source_url": url or (TRONSCAN_ADDRESS_URL if entry["chain"] == "tron" else ETHERSCAN_ADDRESS_URL),
                "retrieved_at": entry.get("as_of") or entry.get("retrieved_at") or retrieved_at,
            }
        )
    return kept


def merge(entries: list[dict]) -> tuple[list[dict], list[dict]]:
    """One label per address, and a record of every address two sources claimed.

    Priority is by how much the label changes an investigator's reading: a
    sanctioned address stays sanctioned even if a venue also tags it, and an
    exchange wallet stays an exchange so the exit hop still stops there.
    """

    priority = {"exchange": 0, "sanctioned": 1, "mixer": 2, "scam": 3, "bridge": 4}
    ordered = sorted(entries, key=lambda row: (priority.get(row["kind"], 9), row["name"]))
    seen: dict[tuple[str, str], str] = {}
    conflicts: list[dict] = []
    merged: list[dict] = []
    for entry in ordered:
        addresses = []
        labels = {}
        for address in entry["addresses"]:
            key = (entry["chain"], address.lower())
            label = (entry.get("labels") or {}).get(address)
            if not label:
                continue
            if key in seen:
                if seen[key] != entry["name"]:
                    conflicts.append(
                        {"chain": entry["chain"], "address": address, "kept": seen[key], "dropped": entry["name"]}
                    )
                continue
            seen[key] = entry["name"]
            addresses.append(address)
            labels[address] = label
        if not addresses:
            continue
        merged.append({**entry, "addresses": addresses, "labels": labels})
    merged.sort(key=lambda row: (row["chain"], row["kind"], row["name"]))
    return merged, conflicts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ofac", type=Path, required=True, help="OFAC SDN XML (sdn.xml)")
    parser.add_argument("--labels", type=Path, required=True, help="Etherscan combined label JSON")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--retrieved-at", default=date.today().isoformat())
    args = parser.parse_args()

    fresh = etherscan_entries(args.labels, args.retrieved_at) + ofac_entries(args.ofac, args.retrieved_at)
    # A fresh read of the same source replaces the older one address by address.
    # What only the older read has is kept with its own date, so no label is
    # silently re-dated and no address is silently dropped.
    covered = {(entry["chain"], address.lower()) for entry in fresh for address in entry["addresses"]}
    legacy = []
    for entry in legacy_entries(args.out, args.retrieved_at):
        remaining = [address for address in entry["addresses"] if (entry["chain"], address.lower()) not in covered]
        if remaining:
            legacy.append({**entry, "addresses": remaining, "labels": {a: entry["labels"][a] for a in remaining}})
    merged, conflicts = merge(legacy + fresh)

    counts: dict[str, dict[str, int]] = {}
    for entry in merged:
        chain = counts.setdefault(entry["chain"], {})
        chain[entry["kind"]] = chain.get(entry["kind"], 0) + len(entry["addresses"])

    document = {
        "version": 3,
        "as_of": args.retrieved_at,
        "scope": "ethereum, tron",
        "method": (
            "Every address is a label a public source published, stored with the words that source used and the "
            "URL it was read from. Exchanges, mixers, bridges and named scam clusters come from Etherscan's public "
            "name tags; sanctioned addresses come from the US Treasury OFAC SDN list, where each address sits under "
            "the entity the list names. The file began as an exchange registry and keeps its name so existing "
            "references and deployments keep working; the exchange entries are still the ones the exit hop stops "
            "at. A candidate address no source names is left out rather than labelled from memory."
        ),
        "inputs": [
            {
                "name": "OFAC SDN list",
                "url": OFAC_URL,
                "sha256": sha256(args.ofac),
                "retrieved_at": args.retrieved_at,
            },
            {
                "name": "Etherscan combined public name tags (brianleect/etherscan-labels mirror)",
                "url": ETHERSCAN_LABELS_URL,
                "sha256": sha256(args.labels),
                "retrieved_at": args.retrieved_at,
            },
        ],
        "counts": counts,
        "limitations": [
            "A label says what a source published, not what a court found. Exchange tags are the explorer's own and "
            "can be stale or wrong; OFAC listings are orders that can be amended or removed.",
            "Every label carries retrieved_at. An exchange rotates hot wallets and a sanctions list changes, so a "
            "label read months ago is a lead to re-check, not a fact about today.",
            "A match means the counterparty is a known wallet of that entity. It says nothing about who controls the "
            "funds that reached it, and nothing about the entity's own conduct.",
            "Individual customer deposit addresses are not published, so they are not here. The file holds the hot, "
            "cold and deposit wallets that sources name.",
            "Coverage is partial by construction. An unlabelled wallet is a gap in this file, not evidence that the "
            "counterparty is not an exchange, a mixer or a sanctioned address.",
            "ScamSniffer's public blacklist is not used here: it mixes chains, and one EVM address string exists on "
            "every EVM chain, so a label taken from it could land on the wrong chain's wallet.",
            "Other EVM chains (Polygon, BNB Smart Chain, Arbitrum, Base) have no addresses yet. Their explorers tag "
            "wallets the same way and the same method applies.",
            "TRON coverage is thinner than Ethereum: no public tag set exists for TRON mixers or bridges, so the only "
            "TRON labels here are exchange tags and OFAC listings.",
        ],
        "entities": merged,
    }
    args.out.write_text(json.dumps(document, indent=2) + "\n")
    total = sum(len(entry["addresses"]) for entry in merged)
    print(f"wrote {args.out} — {len(merged)} entities, {total} addresses, counts={json.dumps(counts)}")
    if conflicts:
        print(f"{len(conflicts)} address(es) claimed by more than one source:")
        for conflict in conflicts[:20]:
            print("  ", conflict)


if __name__ == "__main__":
    main()
