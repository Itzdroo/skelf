"""Decode asked the provider once per log, and it was most of the trace.

A 51-block case spent 45 of its 67 seconds in decode, which was 132 sequential
round trips at about a third of a second each: a block timestamp per log and a
symbol and decimals per token. These tests pin the batched read and, more
importantly, the two rules the batch must not break: a provider that refuses the
batch leaves the serial path to work, and a token whose symbol cannot be read is
named by its address rather than given an invented one.
"""

from __future__ import annotations

import pytest

from app.services.web3_client import _decode_string


def _abi_string(text: str) -> str:
    raw = text.encode()
    padded = raw + b"\x00" * ((32 - len(raw) % 32) % 32)
    return "0x" + (32).to_bytes(32, "big").hex() + len(raw).to_bytes(32, "big").hex() + padded.hex()


def _bytes32(text: str) -> str:
    raw = text.encode()[:32]
    return "0x" + (raw + b"\x00" * (32 - len(raw))).hex()


def test_a_symbol_reads_in_both_abi_shapes() -> None:
    assert _decode_string(_abi_string("USDC")) == "USDC"
    assert _decode_string(_bytes32("MKR")) == "MKR", "a bytes32 symbol must not be dropped by the batch path"
    assert _decode_string("0x") is None
    assert _decode_string("not hex") is None


def test_a_batch_fills_the_timestamp_cache_in_one_request(monkeypatch) -> None:
    from app.services.web3_client import EthereumClient

    client = EthereumClient.__new__(EthereumClient)
    client._timestamp_cache = {}
    calls = []

    def fake_batch(payload):
        calls.append(payload)
        return [{"jsonrpc": "2.0", "id": entry["id"], "result": {"timestamp": hex(1000 + index)}} for index, entry in enumerate(payload)]

    monkeypatch.setattr(client, "_batch_post", fake_batch)
    client.prefetch_block_timestamps([10, 11, 12, 11])

    assert len(calls) == 1, "three unique blocks should be one batch, not three calls"
    assert client._timestamp_cache == {10: 1000, 11: 1001, 12: 1002}


def test_a_refused_batch_falls_back_to_the_serial_read(monkeypatch) -> None:
    from app.services.web3_client import EthereumClient

    client = EthereumClient.__new__(EthereumClient)
    client._timestamp_cache = {}
    asked = []

    monkeypatch.setattr(client, "_batch_post", lambda payload: None)
    monkeypatch.setattr(client, "get_block_timestamp", lambda number: asked.append(number) or 7)

    client.prefetch_block_timestamps([20, 21])

    assert asked == [20, 21], "a refused batch has to leave the serial path doing the work"


def test_a_token_whose_symbol_cannot_be_read_keeps_its_placeholder(monkeypatch) -> None:
    from app.services.web3_client import EthereumClient

    client = EthereumClient.__new__(EthereumClient)
    client._token_cache = {}
    client.checksum_address = lambda address: address
    serial = []

    monkeypatch.setattr(client, "_batch_post", lambda payload: [{"jsonrpc": "2.0", "id": 0, "result": "0x"}])
    monkeypatch.setattr(client, "get_token_metadata", lambda address: serial.append(address))

    client.prefetch_token_metadata(["0xabc"])

    assert serial == ["0xabc"], (
        "an unreadable symbol must go back through the serial path, which names the token by address, "
        "rather than being cached under an invented name"
    )


def test_the_batch_runs_against_a_recorded_real_response(monkeypatch) -> None:
    """The stub is what let a NameError reach production.

    The unit tests above replace _batch_post wholesale, so they proved the parser
    matched my guess and nothing more: the deployed failure was a missing import
    inside _batch_post itself, which no stubbed test could see. This one runs the
    real body against a response recorded from a public endpoint, so the request
    is built, encoded and parsed for real.
    """

    import json
    import pathlib
    import urllib.request

    from app.services.web3_client import EthereumClient

    fixture = json.loads((pathlib.Path(__file__).parent / "fixtures" / "rpc_batch_responses.json").read_text())

    class _Response:
        def __init__(self, payload):
            self._body = json.dumps(payload).encode()

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        body = json.loads(request.data.decode())
        if body and body[0]["method"] == "eth_getBlockByNumber":
            return _Response(fixture["blocks"])
        return _Response(fixture["token_calls"])

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    client = EthereumClient.__new__(EthereumClient)
    client._timestamp_cache = {}
    client._token_cache = {}
    client.settings = type("S", (), {"rpc_timeout_seconds": 20})()
    fake_w3 = type("W", (), {"provider": type("P", (), {"endpoint_uri": "https://example.invalid", "get_request_headers": lambda self: {}})()})()
    client._providers = [("fake", fake_w3)]
    client._active_provider = 0
    client._noted_providers = set()

    client.prefetch_block_timestamps([16905890, 16905891])
    assert client._timestamp_cache == {16905890: 0x641EEF23, 16905891: 0x641EEF2F}

    client.checksum_address = lambda address: fixture["usdt"]
    client.prefetch_token_metadata([fixture["usdt"]])
    token = client._token_cache[fixture["usdt"].lower()]
    assert token.symbol == "USDT", "the recorded eth_call answer should decode to USDT"
    assert token.decimals == 6
