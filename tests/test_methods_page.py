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
    """The landing page offers four tiers; this page may not say they do not exist.

    The two pages are read by the same person within a minute of each other, and a
    line saying the tiers are not shipped contradicts the page a client is being
    told to reply to. What is genuinely not built stays named.
    """

    methods = page_text()
    landing = (PAGE.parent / "index.html").read_text()

    assert "Practice" in landing and "Retainer" in landing, "the offer is on the landing page"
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


def test_the_tiers_count_cases_where_the_free_tier_counts_traces() -> None:
    """Free counts traces, every paid tier counts cases.

    The units are different on purpose: a free trace is a single lookup, a paid
    case is a full report. Counting both in traces made the cheapest paid tier look
    worse than free, which is what this copy replaced.
    """

    landing = (PAGE.parent / "index.html").read_text()

    for phrase in (
        "One trace a day",
        "<h3>Report</h3>",
        "One case",
        "Fifteen cases",
        "Forty cases a month",
        "A hundred cases a month",
    ):
        assert phrase in landing, phrase

    # No paid tier is described in traces, and the old unit counts are gone.
    assert "Four traces a month" not in landing
    assert "Eight traces a month" not in landing
    assert "Three traces a day" not in landing
    assert "Ten cases a month" not in landing
    assert "Thirty cases a month" not in landing
    # The founding rate was never quoted to anyone and no longer maps onto a tier.
    assert "founding rate" not in landing.lower()
    assert "12,500" not in landing
    # The Report tier is the one that says what it does not include.
    assert "No case history and no watchlist" in landing
    for price in ("2,500", "25,000", "50,000", "1,25,000"):
        assert price in landing, price


def test_the_pricing_block_does_not_add_a_tax_or_promise_a_checkout() -> None:
    """No GST: the product is not registered for it and cannot add it.

    And the block must not read as a checkout, because nothing behind a tier is
    metered - the methods page says so, and the two pages are read together.
    """

    landing = (PAGE.parent / "index.html").read_text()
    assert "GST" not in landing
    note = landing.split('class="pricing-note"', 1)[1].split("</p>", 1)[0]
    assert "no checkout" in note
    assert "metered or gated in the demo" in note
