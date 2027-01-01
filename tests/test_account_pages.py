"""The two account pages, and the ladder they must not drift from.

Settings and Subscription are files served by the app, so what they can get
wrong is silent: a tier list that stops matching the site's prices, a page no
header links to, or a theme toggle that is not loaded before the page paints.
Each of those is checked here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
SITE = Path(__file__).resolve().parents[1] / "site"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_DEMO", "false")
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "account.sqlite3"))
    return TestClient(create_app())


def test_both_pages_are_served(client):
    settings = client.get("/settings")
    subscription = client.get("/subscription")
    assert settings.status_code == 200
    assert subscription.status_code == 200
    assert "Settings" in settings.text
    assert "Subscription" in subscription.text


def test_every_header_reaches_both_pages():
    pages = [path for path in STATIC.glob("*.html") if 'class="topbar"' in path.read_text()]
    assert pages, "no page has a header"
    missing = [page.name for page in pages if 'href="/settings"' not in page.read_text() or 'href="/subscription"' not in page.read_text()]
    assert not missing, f"headers with no route to the account pages: {missing}"


def test_the_theme_is_applied_before_the_body_paints():
    for name in ("settings.html", "subscription.html", "index.html", "login.html"):
        text = (STATIC / name).read_text()
        head = text.split("</head>")[0]
        assert "/static/theme.js" in head, f"{name} does not load the theme before the body"
    theme_js = (STATIC / "theme.js").read_text()
    assert "skelf-theme" in theme_js
    assert "editorial" in theme_js and "daylight" in theme_js


def test_the_toggle_offers_both_themes():
    text = (STATIC / "settings.html").read_text()
    assert 'data-theme-choice="editorial"' in text
    assert 'data-theme-choice="daylight"' in text
    themes = (STATIC / "themes.css").read_text()
    assert 'html[data-theme="daylight"]' in themes


def _tiers_from_site() -> list[tuple[str, str]]:
    """The published ladder: each tier's name and the price beside it."""

    text = (SITE / "pricing.html").read_text()
    rows = re.findall(r'<h2 class="tier-name">([^<]+)</h2>\s*<p class="tier-price">(.*?)</p>', text, re.S)
    return [(name.strip(), re.sub(r"<[^>]+>", " ", price).split()) for name, price in rows]


def _tiers_from_app() -> list[tuple[str, str]]:
    text = (STATIC / "subscription.html").read_text()
    rows = re.findall(r'<span class="tier-name">([^<]+)</span>\s*<span class="tier-price">(.*?)</span>\s*</div>', text, re.S)
    return [(name.strip(), re.sub(r"<[^>]+>", " ", price).split()) for name, price in rows]


def test_the_app_ladder_is_the_site_ladder():
    """The app must not publish a price the site does not.

    A subscription page that drifts from the pricing page is a page that quotes
    a customer a number the business does not charge.
    """

    site = _tiers_from_site()
    app_ladder = _tiers_from_app()
    assert site, "no tiers found on the site's pricing page"
    assert [name for name, _ in site] == [name for name, _ in app_ladder]
    assert site == app_ladder, f"prices differ: site {site} vs app {app_ladder}"


def test_the_page_says_it_takes_no_payment():
    """The page has to say how a paid tier is got, and that nothing is charged.

    During beta a paid tier is requested rather than bought, so the sentence
    names the request and the fact that it is free, and still says plainly that
    this page takes no payment.
    """

    text = " ".join((STATIC / "subscription.html").read_text().lower().split())
    assert "does not take a payment" in text
    # The paid tier is paid for on the pricing page, by UPI, and the case is run
    # by hand. The page used to say a paid tier was free during beta, which is a
    # different product from the one the pricing page sells.
    assert "paid by upi" in text
    assert "free during beta" not in text
    assert "gst" not in text
