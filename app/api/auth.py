"""Sign-in, and the cookie that carries it.

The login is Supabase's third-party sign-in (GitHub now, Google when its client
exists). Supabase hands the browser tokens; this module turns them into one
HttpOnly cookie so the session is not readable by a script on the page, which is
also what the privacy page promises: the only cookie we set is the one keeping
you signed in.

The cookie holds the refresh token, not the access token: an access token expires
in an hour and a page reload would sign the reader out. The refresh token is
exchanged for a fresh access token on each request that needs one, so a revoked
session stops working at the next refresh.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "skelf_session"
COOKIE_MAX_AGE = 60 * 60 * 24 * 30  # thirty days; Supabase's own refresh expiry governs


class SessionRequest(BaseModel):
    refresh_token: str = Field(min_length=10)


def _supabase(settings: Any) -> tuple[str, str]:
    url = (getattr(settings, "supabase_url", "") or "").rstrip("/")
    key = getattr(settings, "supabase_anon_key", "") or ""
    if not url or not key:
        raise HTTPException(
            status_code=503,
            detail={"message": "Sign-in is not configured on this deployment.", "details": {}},
        )
    return url, key


def _user_for_refresh_token(url: str, key: str, refresh_token: str) -> dict[str, Any] | None:
    """The account behind a refresh token, or None when it is no longer valid."""

    try:
        response = requests.post(
            f"{url}/auth/v1/token?grant_type=refresh_token",
            headers={"apikey": key, "Content-Type": "application/json"},
            json={"refresh_token": refresh_token},
            timeout=10,
        )
    except requests.RequestException:
        logger.warning("supabase_refresh_unreachable")
        return None
    if response.status_code != 200:
        return None
    payload = response.json()
    user = payload.get("user") or {}
    return {
        "email": user.get("email"),
        "user_id": user.get("id"),
        "provider": (user.get("app_metadata") or {}).get("provider"),
        "access_token": payload.get("access_token"),
        "refresh_token": payload.get("refresh_token") or refresh_token,
    }


# The providers this page knows how to start. Supabase's own settings say which
# of them are switched on; a provider that is off never gets a button.
# The order here is the order the buttons appear in: Google first, because the
# buyers this is sold to - cyber cell officers, lawyers, compliance desks - have a
# Google account and mostly do not have a GitHub one.
PROVIDER_ALLOWLIST = ("google", "github")
SETTINGS_TTL_SECONDS = 60
_settings_cache: dict[str, Any] = {"at": None, "providers": []}


def user_for_token(settings: Any, token: str) -> dict[str, Any] | None:
    """The account behind a session cookie, or None when the cookie is spent."""

    url, key = _supabase(settings)
    return _user_for_refresh_token(url, key, token)


def enabled_providers(url: str, key: str) -> list[str]:
    """The third-party providers this project has switched on, cached for a minute.

    A button for a provider that is not enabled is a dead end, and the page cannot
    tell from the outside, so the answer comes from Supabase itself. Any failure
    answers with no providers: a page with no button is honest, one with a button
    that errors is not.
    """

    now = time.monotonic()
    # None means nothing has been fetched yet. A zero sentinel would be wrong on a
    # fresh container, where monotonic() is itself only a few seconds past zero:
    # the first page load after boot would be told there are no providers at all.
    last = _settings_cache["at"]
    if last is not None and now - float(last) < SETTINGS_TTL_SECONDS:
        return list(_settings_cache["providers"])
    providers: list[str] = []
    try:
        response = requests.get(f"{url}/auth/v1/settings", headers={"apikey": key}, timeout=5)
        if response.status_code == 200:
            external = (response.json() or {}).get("external") or {}
            providers = [name for name in PROVIDER_ALLOWLIST if external.get(name)]
        else:
            logger.warning("supabase_settings_status=%s", response.status_code)
    except (requests.RequestException, ValueError):
        logger.warning("supabase_settings_unreachable")
    _settings_cache["at"] = now
    _settings_cache["providers"] = providers
    return list(providers)


@router.get("/config")
def auth_config(request: Request) -> dict[str, Any]:
    """What the page needs to start a sign-in. Both values are public by design.

    The anon key goes in the browser anyway - Row Level Security is what stops one
    account reading another's rows - so serving it here keeps one source of truth
    for it instead of a copy pasted into a script tag.
    """

    settings = request.app.state.settings
    url = (getattr(settings, "supabase_url", "") or "").rstrip("/")
    key = getattr(settings, "supabase_anon_key", "") or ""
    return {
        "supabase_url": url,
        "supabase_anon_key": key,
        "providers": enabled_providers(url, key) if url and key else [],
    }


@router.post("/session")
def create_session(body: SessionRequest, request: Request, response: Response) -> dict[str, Any]:
    """Turn the tokens Supabase handed the browser into one cookie."""

    settings = request.app.state.settings
    url, key = _supabase(settings)
    user = _user_for_refresh_token(url, key, body.refresh_token)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"message": "That sign-in did not complete. Try again.", "details": {}},
        )
    response.set_cookie(
        COOKIE_NAME,
        user["refresh_token"],
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return {"signed_in": True, "email": user["email"]}


@router.post("/signout")
def sign_out(response: Response) -> dict[str, bool]:
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"signed_in": False}


@router.get("/me")
def me(request: Request) -> dict[str, Any]:
    """Who is signed in, from the cookie alone. 401 when nobody is."""

    settings = request.app.state.settings
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail={"message": "Not signed in", "details": {}})
    url, key = _supabase(settings)
    user = _user_for_refresh_token(url, key, token)
    if user is None:
        raise HTTPException(status_code=401, detail={"message": "Not signed in", "details": {}})
    return {"signed_in": True, "email": user["email"], "provider": user["provider"]}
