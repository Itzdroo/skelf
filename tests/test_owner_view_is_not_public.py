"""The owner's own analytics view is not on the public page.

The key field sat in the served HTML above the sample case file. On a page that
leads are sent to, that reads as unfinished, and it advertises that there is an
admin view worth guessing a key for. Nothing about it ships now: the page builds
it only when asked, with ?owner=1 or Ctrl/Cmd + Shift + O.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_public_page_carries_no_trace_of_the_owner_view() -> None:
    page = (ROOT / "app" / "static" / "index.html").read_text()
    for forbidden in ("owner-key", "owner-panel", "owner-toggle", "Owner key", "OWNER KEY"):
        assert forbidden not in page, f"{forbidden} is in the public HTML"


def test_the_owner_view_is_built_on_request_and_still_reachable() -> None:
    script = (ROOT / "app" / "static" / "app.js").read_text()
    assert "function buildOwnerPanel(" in script
    assert 'get("owner") === "1"' in script
    # the shortcut chord, so he can reach it without the URL
    assert 'event.key.toLowerCase() === "o"' in script
    # and the form it builds still has the field the rest of the code reads
    assert 'ownerPanel.querySelector("#owner-key")' in script
