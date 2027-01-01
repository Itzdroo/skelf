"""A block number belongs to one chain, so switching chains must clear the range.

Ethereum block 16905890 is not a TRON block. The form used to carry the range
across a chain change, which sent the new chain a window that does not exist on
it, and the trace then answered about the wrong place.
"""

from __future__ import annotations

from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "app.js"


def test_chain_change_clears_from_block_and_resets_to_block():
    body = APP_JS.read_text().split("function applyChainHints(", 1)[1].split("\n}", 1)[0]
    assert 'hintedChain !== key' in body
    assert 'fromBlock.value = ""' in body
    assert 'toBlock.value = "latest"' in body
