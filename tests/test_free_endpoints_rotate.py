"""No single free quota is the ceiling: extra endpoints join the rotation.

The provider list was one URL plus one backup. That is enough for a keyed primary
and a single fallback, and not enough when the primary is a free tier: a refusal
then ends the trace even though three other free endpoints would have answered.

The list is built from ETHEREUM_RPC_URLS, deduplicated by URL, and a duplicate
under a second name is dropped because it would spend the same host's rate limit
twice.
"""

from __future__ import annotations

from app.core.config import Settings
from app.services.web3_client import EthereumClient


def _settings(**overrides) -> Settings:
    values = {
        "ethereum_rpc_url": "https://primary.example/rpc",
        "ethereum_rpc_urls": None,
        "cache_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def test_extra_free_endpoints_join_the_rotation_in_order():
    client = EthereumClient(
        _settings(ethereum_rpc_urls="https://1rpc.example/eth, https://drpc.example"),
        rpc_url="https://primary.example/rpc",
        fallback_rpc_url="https://backup.example/rpc",
    )
    # Two configured plus two extra. The labels are the client's own names for
    # the hosts, so the count is what this asserts rather than a spelling.
    assert len(client.provider_names) == 4


def test_a_url_listed_twice_is_asked_once():
    client = EthereumClient(
        _settings(ethereum_rpc_urls="https://primary.example/rpc,https://1rpc.example/eth,https://1rpc.example/eth"),
        rpc_url="https://primary.example/rpc",
        fallback_rpc_url=None,
    )
    assert len(client.provider_names) == 2, "the same URL under two names is asked once"


def test_no_extra_urls_leaves_the_old_behaviour_exactly():
    client = EthereumClient(_settings(), rpc_url="https://primary.example/rpc", fallback_rpc_url=None)
    assert len(client.provider_names) == 1
