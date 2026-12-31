"""Every asset the marketing site points at has to be in the bundle.

The site's own pages shipped a figure whose image and PDF were never committed:
/assets/euler-case.jpg, its webp siblings and /assets/euler-case-file.pdf all
answered 404 on the live site, so the section showed alt text and a dead link.
Nothing in the app's tests looks at site/ at all, which is how it survived.

This reads each page for the local paths it references and checks the file is
there. External links are somebody else's uptime and are left alone.
"""

from __future__ import annotations

import re
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "site"
PAGES = sorted(SITE.glob("*.html"))

# A local reference: a root-relative path in src, href or srcset, ending in a
# file extension. Anything starting with // or http is off-site.
LOCAL_REF = re.compile(r'(?:src|href)="(/[^"#?]+)"')
SRCSET = re.compile(r'srcset="([^"]+)"')


def _local_paths(html: str) -> set[str]:
    paths = set()
    for match in LOCAL_REF.finditer(html):
        path = match.group(1)
        if path.startswith("/assets/") or path.endswith((".pdf", ".png", ".jpg", ".webp", ".svg", ".ico")):
            paths.add(path)
    for match in SRCSET.finditer(html):
        for candidate in match.group(1).split(","):
            piece = candidate.strip().split(" ")[0]
            if piece.startswith("/assets/"):
                paths.add(piece)
    return paths


def test_the_site_pages_are_found() -> None:
    assert PAGES, "no site pages to check"


def test_every_local_asset_a_page_points_at_exists() -> None:
    missing = []
    for page in PAGES:
        for path in _local_paths(page.read_text()):
            if not (SITE / path.lstrip("/")).exists():
                missing.append(f"{page.name} -> {path}")
    assert not missing, "the site points at files that are not in the bundle:\n" + "\n".join(missing)


def test_the_swerve_case_file_is_the_same_document_on_both_paths() -> None:
    """The unversioned path is the one people already have.

    The v1 file did not reconcile with its own table, and the card moved to v2.
    Anyone holding the old link would have kept fetching the wrong number, so the
    old path carries the corrected bytes: the two files are the same document,
    and a future edit to one has to reach the other.
    """

    v1 = SITE / "assets" / "swerve-case-file-2026-12.pdf"
    v2 = SITE / "assets" / "swerve-case-file-2026-12-v2.pdf"
    assert v1.read_bytes() == v2.read_bytes(), "the old Swerve link serves a different document from the card's"
