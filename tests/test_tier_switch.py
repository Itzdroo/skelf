"""The beta switch: a request that is stored, an account that is uncapped, and
a count the owner can read.

A paid tier is free while Skelf is early. That makes the switch the product's
only revenue-shaped action, so three things have to hold and each one is pinned
here:

* the record exists - who, when, which tier, what they wrote - because the count
  of switches is the point of the exercise;
* the cap it lifts is real, and it lifts for that account only;
* an anonymous visitor is asked to sign in rather than quietly stored against an
  address we cannot attach anything to.

The tests use the SQLite side of the store, which is the same code path the
deployed Postgres one runs.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.main import create_app
from app.services.analytics import AnalyticsStore

CONSENT = (
    "I agree that Skelf may email me about Skelf. What you type here, your name, email, organisation and the note "
    "about your case, is stored so we can reply to you. Your case description is not shared with anyone outside "
    "Skelf. Reply to that email to have it deleted and we will."
)


@pytest.fixture()
def store(tmp_path) -> AnalyticsStore:
    return AnalyticsStore(database_url=None, sqlite_path=tmp_path / "analytics.sqlite3")


def _app_with(monkeypatch, tmp_path, store: AnalyticsStore):
    monkeypatch.setenv("PERSISTENCE_PATH", str(tmp_path / "app.sqlite3"))
    app = create_app()
    app.state.analytics = store
    return app


def _body(**overrides):
    body = {
        "tier": "case-pass",
        "name": "A Investigator",
        "organisation": "Chambers LLP",
        "case_note": "A client lost USDC to an approval drain in March.",
        "consent": True,
    }
    body.update(overrides)
    return body


def test_a_switch_is_stored_with_who_which_tier_and_what_they_wrote(store) -> None:
    record = store.add_tier_switch(
        account_key="account:abc",
        email="someone@example.com",
        name="A Investigator",
        organisation="Chambers LLP",
        tier="investigator",
        case_note="A client lost USDC to an approval drain in March.",
    )

    assert record["tier"] == "investigator"
    switches = store.list_tier_switches()
    assert len(switches) == 1
    assert switches[0]["email"] == "someone@example.com"
    assert switches[0]["organisation"] == "Chambers LLP"
    assert switches[0]["case_note"].startswith("A client lost USDC")
    assert store.tier_switch_summary()["count"] == 1
    assert store.tier_switch_summary()["by_tier"] == {"investigator": 1}


def test_switching_twice_is_one_person_not_two(store) -> None:
    for tier in ("case-pass", "firm"):
        store.add_tier_switch(
            account_key="account:abc",
            email="someone@example.com",
            name="A Investigator",
            organisation="",
            tier=tier,
            case_note="same case",
        )

    assert store.tier_switch_summary()["count"] == 1
    assert store.list_tier_switches()[0]["tier"] == "firm", "the newest choice should win"


def test_an_anonymous_request_is_asked_to_sign_in(monkeypatch, tmp_path, store) -> None:
    app = _app_with(monkeypatch, tmp_path, store)

    with TestClient(app) as http:
        response = http.post("/api/tier-switch", json=_body())

    assert response.status_code == 401
    assert "Sign in" in response.json()["detail"]["message"]
    assert store.tier_switch_summary()["count"] == 0


def test_a_signed_in_request_is_stored_and_lifts_the_cap(monkeypatch, tmp_path, store) -> None:
    monkeypatch.setattr(routes, "user_for_token", lambda settings, token: {"email": "someone@example.com"})
    app = _app_with(monkeypatch, tmp_path, store)
    routes._lifted_accounts.clear()
    routes._lifted_loaded = False

    with TestClient(app) as http:
        http.cookies.set("skelf_session", "refresh-token-value")
        response = http.post("/api/tier-switch", json=_body())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["cap_lifted"] is True
    assert body["email"] == "someone@example.com"
    assert "not built yet" in body["unlocks"], "the response must not imply the depth features exist"

    key = "account:" + __import__("hashlib").sha256(b"refresh-token-value").hexdigest()[:16]
    assert key in routes._lifted_accounts
    routes._daily_traces.clear()
    for _ in range(5):
        assert routes.daily_trace_limited(key) is False, "a switched account was still capped"
    assert store.tier_switch_summary()["count"] == 1
    routes._lifted_accounts.clear()


def test_a_request_without_consent_is_refused(monkeypatch, tmp_path, store) -> None:
    monkeypatch.setattr(routes, "user_for_token", lambda settings, token: {"email": "someone@example.com"})
    app = _app_with(monkeypatch, tmp_path, store)

    with TestClient(app) as http:
        http.cookies.set("skelf_session", "refresh-token-value")
        response = http.post("/api/tier-switch", json=_body(consent=False))

    assert response.status_code == 422
    assert store.tier_switch_summary()["count"] == 0


def test_the_owner_view_counts_the_switches(monkeypatch, tmp_path, store) -> None:
    store.add_tier_switch(
        account_key="account:abc",
        email="someone@example.com",
        name="A Investigator",
        organisation="Chambers LLP",
        tier="case-pass",
        case_note="one case",
    )
    app = _app_with(monkeypatch, tmp_path, store)

    with TestClient(app) as http:
        refused = http.get("/api/tier-switch")
        assert refused.status_code in (401, 403, 404)

    monkeypatch.setenv("ADMIN_KEY", "test-admin-key")
    app = _app_with(monkeypatch, tmp_path, store)
    with TestClient(app) as http:
        allowed = http.get("/api/tier-switch", headers={"x-admin-key": "test-admin-key"})

    assert allowed.status_code == 200, allowed.text
    payload = allowed.json()
    assert payload["summary"]["count"] == 1
    assert payload["switches"][0]["tier"] == "case-pass"


def test_the_pages_carry_the_approved_words_and_nothing_stronger() -> None:
    root = Path(__file__).resolve().parents[1]
    subscription = (root / "app" / "static" / "subscription.html").read_text()
    pricing = (root / "site" / "pricing.html").read_text()

    def squashed(text: str) -> str:
        return " ".join(text.split())

    for page in (subscription, pricing):
        flat = squashed(page)
        assert "paid by upi" in flat.lower()
        assert "run by hand" in flat.lower()
        # A mailto is right for sending a payment reference; it is wrong as the
        # way a tier is bought. The old assertion banned the link outright, which
        # the UPI flow legitimately needs.
        assert "paid by upi" in page.lower()
        assert "bought by email" not in page.lower()

    assert CONSENT.split(".")[0] in squashed(subscription)
    assert "Do not paste a real client's confidential details yet, there is no signed agreement in place." in squashed(subscription)
    # The site takes UPI now, so a paid tier is no longer "free during beta";
    # the two surfaces must agree that it is paid for, not that it is free.
    assert "Paid by UPI" in squashed(pricing) or "paid by UPI" in squashed(pricing)


def test_the_page_reads_back_the_tier_the_account_holds(monkeypatch, tmp_path, store) -> None:
    """A person who submits and then reads "Free" concludes it did not work."""

    monkeypatch.setattr(routes, "user_for_token", lambda settings, token: {"email": "someone@example.com"})
    app = _app_with(monkeypatch, tmp_path, store)
    routes._lifted_accounts.clear()

    with TestClient(app) as http:
        http.cookies.set("skelf_session", "refresh-token-value")
        assert http.get("/api/tier-switch/me").json()["tier"] is None
        assert http.post("/api/tier-switch", json=_body(tier="investigator")).status_code == 201
        held = http.get("/api/tier-switch/me").json()
        assert held["tier"] == "investigator"
        assert held["cap_lifted"] is True

        removed = http.delete("/api/tier-switch/me").json()
        assert removed["deleted"] is True
        assert http.get("/api/tier-switch/me").json()["tier"] is None

    assert store.tier_switch_summary()["count"] == 0
    key = "account:" + __import__("hashlib").sha256(b"refresh-token-value").hexdigest()[:16]
    routes._daily_traces.clear()
    assert [routes.daily_trace_limited(key) for _ in range(3)] == [False, False, False]
    assert routes.daily_trace_limited(key) is True, "deleting the switch did not put the cap back"
    routes._daily_traces.clear()
    routes._lifted_accounts.clear()


def test_the_payment_sentence_is_the_same_on_both_surfaces() -> None:
    """The site and the app must not tell a buyer different things about paying.

    The site once said a paid tier is bought by email and invoiced while the app
    said it was free during beta and requested. A buyer reads the price on one
    surface and the terms on the other, and the pair of them stopped them asking.
    This is the ladder test's sibling: same sentence, or the suite fails.
    """

    root = Path(__file__).resolve().parents[1]
    site = " ".join((root / "site" / "pricing.html").read_text().split())
    app = " ".join((root / "app" / "static" / "subscription.html").read_text().split())
    terms = " ".join((root / "site" / "terms.html").read_text().split())

    # The paid tier is paid by UPI on the pricing page and the case is run by
    # hand. Both surfaces say it in the same words, and neither still calls a paid
    # tier free - that was the version of the product the app was selling while
    # the site took money.
    # Both surfaces have to say how a paid tier is paid for, in the same words.
    # Case is normalised because one page carries it mid-sentence.
    for page, name in ((site, "site"), (app, "app")):
        flat = page.lower()
        assert "paid by upi" in flat, f"the {name} does not say how a paid tier is paid for"
        assert "run by hand" in flat, f"the {name} does not say who runs a paid case"

    for page in (site, app):
        assert "free during beta" not in page
        assert "gst" not in page.lower(), "a surface still adds GST to a price that is quoted without it"

    # The terms describe payment the same way the two pages do.
    assert "upi" in terms.lower()
