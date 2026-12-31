"""A page that uses a stylesheet's classes has to link that stylesheet.

The /methods contents list was the only blue, underlined text on a cream page
because the page never linked panels.css: every rule for the list, the rule
blocks and the shell existed and none of them applied. Nothing failed, because a
missing stylesheet is invisible to every other check - the page still loads, it
just looks like unstyled HTML.

So this reads the class names each stylesheet defines, finds the pages that use a
class only one of them defines, and requires the page to link that file.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
SHEETS = ("styles.css", "panels.css", "themes.css")


def classes_in(sheet: str) -> set[str]:
    text = (STATIC / sheet).read_text()
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return set(re.findall(r"\.([a-zA-Z][a-zA-Z0-9_-]*)", text))


def pages() -> list[Path]:
    return sorted(STATIC.glob("*.html"))


def used_classes(page: Path) -> set[str]:
    return {
        name
        for attr in re.findall(r'class="([^"]*)"', page.read_text())
        for name in attr.split()
    }


def test_a_page_links_every_stylesheet_it_uses() -> None:
    defined = {sheet: classes_in(sheet) for sheet in SHEETS}
    for page in pages():
        source = page.read_text()
        for sheet in SHEETS:
            only_here = defined[sheet] - set().union(
                *(defined[other] for other in SHEETS if other != sheet)
            )
            shared = used_classes(page) & only_here
            if not shared:
                continue
            assert f"/static/{sheet}" in source, (
                f"{page.name} uses {sorted(shared)[:4]} which only {sheet} defines, "
                f"and does not link it"
            )
