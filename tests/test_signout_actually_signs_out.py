"""A sign-out control that does not sign out is worse than none.

The header's "Sign out" was a link to /login, and a signed-in visitor to /login
gets the real sign-out button and is then redirected to /subscription after a
second and a half. So the header control landed a signed-in reader on their
subscription page, still signed in.
"""

from __future__ import annotations

from pathlib import Path

ACCOUNT_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "account.js"


def test_the_header_signout_posts_the_endpoint() -> None:
    text = ACCOUNT_JS.read_text()
    assert '"/api/auth/signout"' in text
    assert 'method: "POST"' in text


def test_the_header_signout_is_a_button_and_not_a_link_to_login() -> None:
    text = ACCOUNT_JS.read_text()
    start = text.index("function paintSignOutLink")
    end = text.index("function paintAccountLink")
    body = text[start:end]
    assert 'createElement("button")' in body
    assert 'href = "/login"' not in body
    assert 'href="/login"' not in body
