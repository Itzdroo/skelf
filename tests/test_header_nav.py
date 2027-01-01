"""Every page's header gets you where you need to go.

The header shows the signed-in address, so it has to lead somewhere: /login is
the page that holds the sign-out button, and a signed-in reader gets a control
beside the address that says so. The login page also used to drop the tracer and
the token check from its nav, which made it the one page with no way back to the
work.
"""

from __future__ import annotations

import pathlib

STATIC = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"
PAGES = ["index.html", "check.html", "methods.html", "login.html", "404.html"]


def test_every_page_sends_the_account_link_to_the_page_that_signs_you_out() -> None:
    """The link exists on every page, in one of two states.

    It ships as a neutral loading state, because a signed-out control shown before
    the session resolves reads as being logged out on a slow connection. The script
    paints the address and sets href to /login; this holds both states to the
    sign-in page so the destination cannot drift.
    """

    for name in PAGES:
        html = (STATIC / name).read_text()
        assert 'id="account-link"' in html, name
        assert 'id="account-link" aria-busy="true"' in html, (
            f"{name} ships the account link in a resolved state; it must start neutral "
            "until the session is read"
        )
        assert "Reading your session..." in html, name
    script = (STATIC / "account.js").read_text()
    assert 'link.href = "/login";' in script
    assert 'link.removeAttribute("aria-busy")' in script


def test_the_login_page_keeps_the_same_nav_as_the_rest() -> None:
    html = (STATIC / "login.html").read_text()
    assert '<a class="topbar-link" href="/">Trace a wallet</a>' in html
    assert '<a class="topbar-link" href="/check">Check a token contract</a>' in html
    assert '<a class="topbar-link" href="/methods">Methods</a>' in html
    assert 'href="https://skelf.vercel.app/pricing"' in html


def test_a_signed_in_reader_gets_a_control_beside_the_address() -> None:
    source = (STATIC / "account.js").read_text()
    assert 'control.textContent = "Sign out"' in source
    # It used to be a link to /login, which shows the real sign-out and then
    # redirects a signed-in visitor to /subscription: the header control left
    # them signed in. It posts the endpoint now.
    assert 'control.href = "/login"' not in source
    assert '"/api/auth/signout"' in source
    assert "paintSignOutLink(link, signedIn)" in source
    # And it is taken away again when the session goes.
    assert "if (existing) existing.remove()" in source
