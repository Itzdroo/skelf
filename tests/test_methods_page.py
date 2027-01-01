"""The methods page is public, and it has to say the things the code does.

Ten firms were sent the demo link before this page existed. A stranger landing
on it needs to know how a flag is decided and who the product is not for, in
the product's own words rather than a README buried in a repository. These
tests hold the page to the code: every rule family the detector emits has to be
named on it, the model has to be described as provisional, and the things the
owner insisted stay private must not appear.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

PAGE = Path(__file__).resolve().parents[1] / "app" / "static" / "methods.html"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "cache.sqlite3"))
    monkeypatch.setenv("ANALYTICS_DB_PATH", str(tmp_path / "analytics.sqlite3"))
    monkeypatch.setenv("ADMIN_KEY", "test-key")
    return TestClient(create_app())


def page_text() -> str:
    return PAGE.read_text()


def test_the_page_is_served(client) -> None:
    response = client.get("/methods")
    assert response.status_code == 200
    assert "Methods - Skelf" in response.text


def test_every_rule_family_the_detector_emits_is_named_on_the_page() -> None:
    """The page promises the named checks, so the names have to match the code."""

    text = page_text().lower()
    for phrase in (
        "peeling chains",
        "splitters and fan-out",
        "mixer and bridge interaction",
        "flash-loan-funded transfers",
        "liquidity drains",
        "exchange touchpoints",
    ):
        assert phrase in text, phrase


def test_it_says_the_model_is_provisional_and_what_it_does_not_do() -> None:
    text = page_text().lower()
    assert "provisional" in text
    assert "does not decide anything" in text
    assert "false positives" in text
    # The page used to promise an unvalidated ranking on TRON. The report no
    # longer ranks TRON at all, so the page says that instead.
    assert "no ranking is produced on tron" in text
    assert "does not transfer" in text


def test_it_says_who_the_product_is_not_for() -> None:
    text = page_text()
    for competitor in ("Chainalysis", "TRM", "Elliptic", "Breadcrumbs"):
        assert competitor in text
    assert "Who this is not for" in text


def test_the_private_things_stay_private() -> None:
    """Thresholds, the exchange registry and the training recipe are not published."""

    text = page_text()
    for leaked in (
        "app/data/exchanges.json",
        "peel_min_path_length",
        "risk_model.json",
        "decision_threshold",
        "0xdAC17F958D2ee523a2206206994597C13D831ec7",
    ):
        assert leaked not in text, leaked


def test_the_check_page_scopes_the_contract_root_refusal_to_tron() -> None:
    """The check page sits next to the trace form, so a reader tests it there.

    It said a contract is refused as a trace root without naming a chain. That
    is true on TRON and false on Ethereum, where a contract root still runs by
    design, so an Ethereum reader was told the tool was broken when it was
    behaving as designed.
    """

    check = (Path(__file__).resolve().parents[1] / "app" / "static" / "check.html").read_text()
    methods = PAGE.read_text()

    paragraph = check[check.index("These are token contracts") :]
    paragraph = paragraph[: paragraph.index("</p>")]

    assert "On TRON" in paragraph, "the refusal has to name the chain it applies to"
    assert "Ethereum" in paragraph and "still runs" in paragraph, (
        "the check page has to say an Ethereum contract root still runs, as the methods page does"
    )
    assert "a token contract is not a trace root: the trace form refuses one" not in check, (
        "the unqualified sentence is what misled the reader"
    )
    assert "On Ethereum a token contract as the root" in methods, (
        "the two pages must agree on the Ethereum behaviour"
    )


def test_the_page_does_not_call_the_paid_tiers_unshipped_once_they_are_offered() -> None:
    """The tiers are sold on the pricing page; this page may not say they do not exist.

    The app's home page carries no tier names any more - that is Dhruv's rule - so
    the offer it has to agree with is the one on the marketing site. What is
    genuinely not built stays named here.
    """

    methods = page_text()
    not_shipped = methods.split("Not shipped, and not claimed", 1)[1]
    assert "Paid tiers" not in not_shipped
    assert "paid tiers" not in not_shipped
    # The things the offer promises and the demo does not do stay on the list.
    lowered = not_shipped.lower()
    # The list keeps naming what is not built, and says it is delivered by hand.
    for phrase in (
        "team case management",
        "uptime commitment",
        "case history",
        "no checkout",
        "work done for you by hand",
    ):
        assert phrase in lowered, phrase


def test_the_app_home_page_carries_no_prices_and_no_tier_names() -> None:
    """Dhruv's instruction: anything about money or tiers stays on the pricing tab.

    The block was on the app's home page for a while, so this pins its absence
    rather than its wording: one link to the pricing page, and no rupee figure or
    tier name anywhere in the page.
    """

    landing = (PAGE.parent / "index.html").read_text()

    assert "https://skelf.vercel.app/pricing" in landing
    assert "\u20b9" not in landing and "&#8377;" not in landing
    for price in ("2,500", "25,000", "50,000", "1,25,000"):
        assert price not in landing, price
    for tier in ("<h3>Free</h3>", "<h3>Report</h3>", "Retainer", "What it costs"):
        assert tier not in landing, tier


def test_the_app_home_page_does_not_promise_a_checkout() -> None:
    """No GST and no checkout on the app: the product is not registered for GST,
    nothing behind a tier is metered, and the pricing page is the place that says
    what a tier costs.
    """

    landing = (PAGE.parent / "index.html").read_text()
    assert "GST" not in landing
    assert "checkout" not in landing.lower()


def test_the_corpus_score_is_described_as_found_not_as_an_accuracy_figure() -> None:
    """One labelled case is one label, and the page must not let it read as a rate."""

    text = page_text()
    assert "found the labelled wallet" in text
    assert "one label is one label" in text
    assert "not an accuracy figure" in text
