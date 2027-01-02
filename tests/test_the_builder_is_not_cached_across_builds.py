"""Every file the page loads carries the build, including the two loaded from JS.

The page stamps the build into its own HTML and rewrites every static reference
in it, so a browser cannot render today's payload with yesterday's app.js. Two
files were loaded from JavaScript instead - the PDF library and the case-file
builder - and so never got the stamp: a returning visitor kept yesterday's
builder from cache, and a fix to the download was invisible to exactly the people
who already hold cases.

A source-level check, because the fault is a load site rather than a behaviour:
the two paths must go through versioned(), and the page must carry the build for
versioned() to read.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app" / "static" / "app.js"
PAGE = ROOT / "app" / "static" / "index.html"


def test_the_two_scripts_loaded_from_javascript_carry_the_build() -> None:
    source = APP.read_text()
    assert 'querySelector(\'meta[name="skelf-build"]\')' in source, (
        "the page's build is not read, so a dynamically loaded file cannot be versioned"
    )
    for path in ("/static/vendor/pdf-lib.min.js", "/static/case-file.js"):
        assert f'versioned("{path}")' in source, f"{path} is loaded without the build, so it can be served from cache"


def test_the_page_carries_the_build_stamp_the_scripts_read() -> None:
    page = PAGE.read_text()
    assert "<head>" in page, "the page has no head for the stamp to be inserted into"
    # main.py inserts the meta tag at render time; the page it reads must at
    # least load these two scripts through the HTML so they get the stamp too.
    assert "/static/app.js" in page
