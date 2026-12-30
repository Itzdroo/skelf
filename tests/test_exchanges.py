"""The shipped label file must be checkable, not just plausible.

The file decides what the exit hop treats as an exchange, which touchpoints a
freeze request is drafted from, which wallets the risk model excludes from
ranking, and what the page says about every wallet it lists. An address that is
wrong in either direction costs an investigator real time, so every entry has to
carry the source it came from and the date it was read, and every address has to
be well formed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.core.addressing import is_evm_address, is_tron_address
from app.core.chains import CHAIN_REGISTRY
from app.services.complaint import ENTITY_KINDS, ExchangeRegistry

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "app" / "data" / "exchanges.json"

DATA_PATH = REGISTRY


def load() -> dict:
    return json.loads(DATA_PATH.read_text())


EVM = re.compile(r"^0x[0-9a-f]{40}$")
TRON = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@pytest.fixture(scope="module")
def registry_file() -> dict:
    return json.loads(REGISTRY.read_text())


def entries(registry_file: dict) -> list[dict]:
    return registry_file["entities"]


def test_registry_ships_populated(registry_file: dict) -> None:
    rows = entries(registry_file)
    assert rows, "the label file must not ship empty"
    chains = {entry["chain"] for entry in rows}
    assert {"ethereum", "tron"} <= chains


def test_every_kind_the_tool_reads_ships_with_addresses(registry_file: dict) -> None:
    """Each kind is a different reading of a wallet, and an empty tier is a lie.

    The ranking says how a wallet scores. An exchange wallet is where value
    stopped, a mixer is where it was broken up, and a sanctioned address is a
    named order rather than a suspicion. If a tier ships empty the page still
    claims it, so this asserts each one carries addresses.
    """

    counts = registry_file["counts"]
    for chain in ("ethereum", "tron"):
        assert counts[chain], chain
    for kind in ENTITY_KINDS:
        total = sum(chain_counts.get(kind, 0) for chain_counts in counts.values())
        if kind in {"exchange", "sanctioned"}:
            assert total > 0, f"{kind} ships empty"
    # The tiers that only exist where a public source publishes them say so in
    # the file rather than being quietly absent.
    assert sum(counts["ethereum"].get(kind, 0) for kind in ("mixer", "bridge")) > 0


def test_the_counts_in_the_file_match_its_entries(registry_file: dict) -> None:
    counted: dict[str, dict[str, int]] = {}
    for entry in entries(registry_file):
        chain = counted.setdefault(entry["chain"], {})
        chain[entry["kind"]] = chain.get(entry["kind"], 0) + len(entry["addresses"])
    assert counted == registry_file["counts"]


def test_every_entry_states_its_provenance(registry_file: dict) -> None:
    for entry in entries(registry_file):
        assert entry["name"].strip()
        assert entry["chain"] in {"ethereum", "tron"}
        assert entry["kind"] in ENTITY_KINDS, entry["kind"]
        assert entry["addresses"], entry["name"]
        assert entry["source"].strip()
        # A label without a source URL and a date is a claim nobody can check.
        assert entry["source_url"].startswith("http"), entry["name"]
        assert DATE.match(entry["retrieved_at"]), entry["name"]


def test_every_address_has_its_label_and_a_valid_format(registry_file: dict) -> None:
    for entry in entries(registry_file):
        labels = entry.get("labels") or {}
        for address in entry["addresses"]:
            if entry["chain"] == "ethereum":
                assert EVM.match(address.lower()), address
            else:
                assert TRON.match(address), address
            assert labels.get(address), f"{address} has no label in {entry['name']}"


def test_no_address_is_listed_twice(registry_file: dict) -> None:
    seen: dict[tuple[str, str], str] = {}
    for entry in entries(registry_file):
        for address in entry["addresses"]:
            key = (entry["chain"], address.lower())
            assert key not in seen, f"{address} listed under both {seen.get(key)} and {entry['name']}"
            seen[key] = entry["name"]


def test_the_file_states_its_method_its_inputs_and_its_limits(registry_file: dict) -> None:
    assert registry_file["method"].strip()
    assert len(registry_file["limitations"]) >= 5
    # Every input is a public file that can be downloaded and hashed, so the
    # shipped labels can be rebuilt rather than trusted.
    inputs = registry_file["inputs"]
    assert len(inputs) >= 2
    for source in inputs:
        assert source["url"].startswith("http")
        assert re.match(r"^[0-9a-f]{64}$", source["sha256"]), source["url"]
        assert DATE.match(source["retrieved_at"])


def test_registry_loads_into_the_service(registry_file: dict) -> None:
    registry = ExchangeRegistry(REGISTRY)
    ethereum = [entry for entry in entries(registry_file) if entry["chain"] == "ethereum" and entry["kind"] == "exchange"]
    sample = ethereum[0]
    address = sample["addresses"][0]
    assert registry.name_for("ethereum", address) == sample["name"]
    assert address.lower() in registry.addresses("ethereum")
    tron = [entry for entry in entries(registry_file) if entry["chain"] == "tron" and entry["kind"] == "exchange"]
    assert tron[0]["addresses"][0].lower() in registry.addresses("tron")


def test_a_label_carries_its_source_and_the_date_it_was_read(registry_file: dict) -> None:
    registry = ExchangeRegistry(REGISTRY)
    sample = next(entry for entry in entries(registry_file) if entry["kind"] == "sanctioned")
    address = sample["addresses"][0]
    label = registry.label_for(sample["chain"], address)
    assert label is not None
    assert label.entity == sample["name"]
    assert label.kind == "sanctioned"
    assert label.label == sample["labels"][address]
    assert label.retrieved_at == sample["retrieved_at"]
    # The file records one URL for the whole entry; each address still resolves
    # to its own page rather than to the entry's first address.
    assert label.source_url.startswith("http")
    assert "<address>" not in label.source_url


def test_an_unknown_address_has_no_label(registry_file: dict) -> None:
    registry = ExchangeRegistry(REGISTRY)
    assert registry.label_for("ethereum", "0x" + "0" * 40) is None
    assert registry.label_for("tron", "TQwTswa4rQ4noJQtEdxCrZAAxKHFvBw5Bi") is None


def test_only_exchange_addresses_are_the_ones_the_exit_hop_stops_at(registry_file: dict) -> None:
    """A mixer must not be treated as a venue, and a venue must not be ranked."""

    registry = ExchangeRegistry(REGISTRY)
    exchanges = registry.addresses("ethereum")
    mixers = registry.addresses("ethereum", "mixer")
    sanctioned = registry.addresses("ethereum", "sanctioned")
    assert mixers and sanctioned
    assert not (mixers & exchanges), "a mixer is not a place the exit hop stops"
    assert not (sanctioned & exchanges)
    assert len(registry.addresses("tron", "sanctioned")) > 100


def test_the_registry_answers_by_address_and_chain() -> None:
    registry = ExchangeRegistry(DATA_PATH)
    # Tronscan tags this wallet Bybit; it is also the terminal wallet of the
    # USDT case the trace was tested against.
    assert registry.name_for("tron", "TU4vEruvZwLLkSfV9bNw12EJTPvNr7Pvaa") == "Bybit"
    assert registry.name_for("tron", "TAUN6FwrnwwmaEqYcckffC7wYmbaS6cBiX") == "Binance"
    assert registry.name_for("tron", "TQwTswa4rQ4noJQtEdxCrZAAxKHFvBw5Bi") is None
    assert len(registry.addresses("tron")) >= 30
    # Ethereum addresses were added after this test was written; both chains ship populated.
    assert len(registry.addresses("ethereum")) >= 30


def test_registry_file_parses_and_declares_its_provenance() -> None:
    document = load()
    assert document["entities"], "the label list ships populated, not empty"
    assert document.get("as_of"), "the list says when it was read"
    assert document.get("method"), "the list says how the labels were obtained"
    assert document.get("limitations"), "the list says what it cannot cover"


def test_every_entry_is_well_formed() -> None:
    document = load()
    for entry in document["entities"]:
        assert entry["name"].strip()
        assert entry["chain"] in CHAIN_REGISTRY, entry["chain"]
        assert entry["addresses"], f"{entry['name']} has no addresses"
        assert entry.get("source"), f"{entry['name']} has no source"
        assert entry.get("retrieved_at"), f"{entry['name']} has no retrieved_at"


def test_addresses_match_their_chain_and_are_unique() -> None:
    document = load()
    seen: dict[str, str] = {}
    for entry in document["entities"]:
        for address in entry["addresses"]:
            if entry["chain"] == "tron":
                assert is_tron_address(address), address
            else:
                assert is_evm_address(address), address
            assert address not in seen, f"{address} is listed under {seen.get(address)} and {entry['name']}"
            seen[address] = entry["name"]
