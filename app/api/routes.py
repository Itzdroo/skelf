from __future__ import annotations

import hashlib
import logging
import multiprocessing
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from app.api.auth import COOKIE_NAME, user_for_token
from app.core.chains import describe_chains

logger = logging.getLogger(__name__)
from app.services.analytics import (
    EVENT_ANALYSIS,
    EVENT_TOKEN_CHECK,
    MAX_ENQUIRY_EMAIL,
    MAX_ENQUIRY_MESSAGE,
    MAX_ENQUIRY_NAME,
    AnalyticsStore,
)
from app.core.exceptions import (
    QUOTA_SPENT_MESSAGE,
    AnalysisTimeoutError,
    AnalyzerError,
    ProviderQuotaError,
)
from app.services import quota_guard
from app.models.schemas import (
    CaseOutcome,
    AnalysisProfile,
    AnalyzeRequest,
    CaseCreateRequest,
    CaseRecord,
    CaseSummary,
    ComplaintPackage,
    ComplaintReportRequest,
    SankeyPayload,
    WatchlistAlert,
    WatchlistCreateRequest,
    WatchlistEntry,
)
from app.services.complaint import build_complaint_package
from app.services.pipeline import AnalysisBudget, FlowAnalyzer
from app.services.token_check import TokenChecker
from app.services.token_identity import PROTECTED_TOKENS, chain_label
from app.services.watchlist import WatchlistScanner
from app.services.persistence import BUILD_ID


router = APIRouter(prefix="/api", tags=["analysis"])


def get_analyzer(request: Request) -> FlowAnalyzer:
    return request.app.state.analyzer


def get_analytics(request: Request) -> AnalyticsStore:
    return request.app.state.analytics


def get_token_checker(request: Request) -> TokenChecker:
    return request.app.state.token_checker


def require_admin(request: Request, key: str | None) -> None:
    """Guard the private analytics and signup-export views.

    The app has no user accounts, so these views are protected by a shared
    ADMIN_KEY env var instead. When ADMIN_KEY is not set they are disabled
    entirely, and a missing or wrong key is answered with the same 404 as a
    route that does not exist: whether the private views are here at all is not
    something a stranger needs to learn from a status code.
    """
    admin_key = request.app.state.settings.admin_key
    provided = request.headers.get("x-admin-key") or key
    # A missing key, a wrong key and no key configured all answer the same 404.
    # A 403 told a stranger that the route exists and that a key would open it,
    # which is information the private views do not need to give.
    if not admin_key or not provided or not secrets.compare_digest(provided, admin_key):
        raise HTTPException(status_code=404, detail="Not found")


class SignupRequest(BaseModel):
    email: str
    consent: bool = True


TIER_SWITCH_TIERS = ("case-pass", "investigator", "firm")
MAX_SWITCH_NAME = 120
MAX_SWITCH_ORGANISATION = 160
MAX_SWITCH_NOTE = 800


class TierSwitchRequest(BaseModel):
    """A request to move onto a paid tier during beta.

    No wallet address and no phone number: a case is a wallet and a window, and
    we do not want one before there is a signed agreement. The email is taken
    from the session, never from the body.
    """

    tier: str
    name: str
    organisation: str = ""
    case_note: str = ""
    consent: bool = False


class EnquiryRequest(BaseModel):
    name: str
    email: str
    message: str
    # Honeypot: the landing page hides this field from people and leaves it
    # empty. Anything in it came from a form-filling bot, and is dropped.
    company: str | None = None


# One in-process sliding window per client address. The demo runs as a single
# instance on Render, so a process-local counter is enough to stop a script
# filling the enquiries table; it is not a shared limiter across instances.
ENQUIRY_WINDOW_SECONDS = 600
ENQUIRY_MAX_PER_WINDOW = 5
_enquiry_hits: dict[str, list[float]] = {}
_enquiry_lock = threading.Lock()


def enquiry_rate_limited(client_ip: str) -> bool:
    """True when this address has already sent its allowance of messages."""
    now = time.monotonic()
    with _enquiry_lock:
        hits = [stamp for stamp in _enquiry_hits.get(client_ip, []) if now - stamp < ENQUIRY_WINDOW_SECONDS]
        if len(hits) >= ENQUIRY_MAX_PER_WINDOW:
            _enquiry_hits[client_ip] = hits
            return True
        hits.append(now)
        _enquiry_hits[client_ip] = hits
        if len(_enquiry_hits) > 2048:
            for key in [k for k, v in _enquiry_hits.items() if not v]:
                _enquiry_hits.pop(key, None)
        return False


# One in-process sliding window per client on the analyze endpoint. Every trace
# costs provider calls, and a cache miss costs about a minute of server time, so
# one person looping the endpoint can spend the free allowance that everyone
# else's traces depend on. Process-local, like the demo's trace slot: the app is
# one instance, and the window is short enough that a restart is not a loophole
# worth closing here.
ANALYZE_WINDOW_SECONDS = 60
ANALYZE_MAX_PER_WINDOW = 6
_analyze_hits: dict[str, list[float]] = {}
_analyze_lock = threading.Lock()


def client_address(request: Request | None) -> str:
    """Who is asking, as far as the proxy in front of us says."""

    if request is None:
        return "unknown"
    forwarded = request.headers.get("x-forwarded-for") or ""
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


SIGNUP_WINDOW_SECONDS = 600
SIGNUP_MAX_PER_WINDOW = 5
_signup_hits: dict[str, list[float]] = {}
_signup_lock = threading.Lock()


def signup_rate_limited(client_ip: str) -> bool:
    """True when this address has already signed up its allowance.

    The box is open on purpose, but it writes a row per request, so an
    uncapped endpoint is a table a script can fill.
    """

    now = time.monotonic()
    with _signup_lock:
        hits = [stamp for stamp in _signup_hits.get(client_ip, []) if now - stamp < SIGNUP_WINDOW_SECONDS]
        if len(hits) >= SIGNUP_MAX_PER_WINDOW:
            _signup_hits[client_ip] = hits
            return True
        hits.append(now)
        _signup_hits[client_ip] = hits
        if len(_signup_hits) > 4096:
            for key in [k for k, v in _signup_hits.items() if not v]:
                _signup_hits.pop(key, None)
        return False


def analyze_rate_limited(client_ip: str) -> bool:
    """True when this address has already used its traces for the window."""

    now = time.monotonic()
    with _analyze_lock:
        hits = [stamp for stamp in _analyze_hits.get(client_ip, []) if now - stamp < ANALYZE_WINDOW_SECONDS]
        if len(hits) >= ANALYZE_MAX_PER_WINDOW:
            _analyze_hits[client_ip] = hits
            return True
        hits.append(now)
        _analyze_hits[client_ip] = hits
        if len(_analyze_hits) > 4096:
            for key in [k for k, v in _analyze_hits.items() if not v]:
                _analyze_hits.pop(key, None)
        return False


# The free tier's published allowance is three traces a day, and until now
# nothing counted them: the only limiter was six a minute, so one script could
# take a day's provider allowance before anyone else's first trace, and a paid
# tier promising "unlimited free-tier traces" was selling what the free tier
# already had. The key is the account where there is one and the connection
# where there is not, because the allowance is per account signed in and per
# client otherwise. The cookie is hashed rather than read, so the counter holds
# no session token. Process-local, like the other limiters here: one instance,
# and the window is a day.
DAILY_WINDOW_SECONDS = 24 * 60 * 60
FREE_TRACES_PER_DAY = 3
_daily_traces: dict[str, list[float]] = {}
_daily_lock = threading.Lock()
# Accounts a beta switch has lifted the cap for. Loaded from the store the
# first time the limiter is asked, so a restart does not put a switched account
# back under three a day.
_lifted_accounts: set[str] = set()
_lifted_loaded = False
# Accounts the limiter skips because they are on TRACE_EXEMPT_EMAILS, and the
# email each account key resolved to, so a trace does not pay a session lookup
# every time it is asked. Only ever holds signed-in accounts.
_exempt_accounts: set[str] = set()
_account_emails: dict[str, str] = {}


def trace_exempt(account_key: str, token: str | None, settings: Any) -> bool:
    """True when this signed-in account is on the exemption list.

    A connection is never exempt: the exemption is for a person who has to
    measure the deployed app, and a client key is not a person. An empty or
    unset list means nobody is exempt, which is the default.
    """

    if not account_key.startswith("account:") or not token:
        return False
    if account_key in _exempt_accounts:
        return True
    exempt = getattr(settings, "trace_exempt_emails", frozenset()) or frozenset()
    if not exempt:
        return False
    email = _account_emails.get(account_key)
    if email is None:
        user = user_for_token(settings, token)
        if not user:
            return False
        email = str(user.get("email") or "").strip().lower()
        _account_emails[account_key] = email
    if email in exempt:
        _exempt_accounts.add(account_key)
        return True
    return False


def daily_trace_key(request: Request | None) -> str:
    """Who the daily allowance belongs to: the account, else the connection."""

    if request is not None:
        cookie = request.cookies.get(COOKIE_NAME)
        if cookie:
            return "account:" + hashlib.sha256(cookie.encode()).hexdigest()[:16]
    return "client:" + client_address(request)


def _daily_hits(key: str, now: float | None = None) -> list[float]:
    moment = time.monotonic() if now is None else now
    return [stamp for stamp in _daily_traces.get(key, []) if moment - stamp < DAILY_WINDOW_SECONDS]


def daily_trace_exhausted(key: str) -> bool:
    """True when this account or connection has already spent its day."""

    if key.startswith("account:") and key in _lifted_accounts:
        return False
    with _daily_lock:
        hits = _daily_hits(key)
        _daily_traces[key] = hits
        return len(hits) >= FREE_TRACES_PER_DAY


def daily_trace_spend(key: str) -> None:
    """Record a trace that was actually walked.

    Called after the analysis, not before it: a request answered from the
    analysis cache in a third of a second is not a trace, and the page says
    "three traces a day", so a visitor who reopens their own case to re-read the
    report must not lose one of them for it.
    """

    if key.startswith("account:") and key in _lifted_accounts:
        return
    now = time.monotonic()
    with _daily_lock:
        hits = _daily_hits(key, now)
        hits.append(now)
        _daily_traces[key] = hits
        if len(_daily_traces) > 4096:
            for stale in [k for k, v in _daily_traces.items() if not v]:
                _daily_traces.pop(stale, None)


def daily_trace_retry_after(key: str) -> int:
    """Seconds until the first of today's traces falls out of the window.

    A client told 3600 on a 24-hour window comes back in an hour and is refused
    again, which teaches it to ignore the header.
    """

    with _daily_lock:
        hits = _daily_hits(key)
    if not hits:
        return 60
    remaining = DAILY_WINDOW_SECONDS - (time.monotonic() - min(hits))
    return max(60, int(remaining))


def daily_trace_limited(key: str) -> bool:
    """True when this account or connection has already spent its day, counting this one."""

    if key.startswith("account:") and key in _lifted_accounts:
        return False
    if daily_trace_exhausted(key):
        return True
    daily_trace_spend(key)
    return False


def require_not_demo(request: Request) -> None:
    """Block stateful investigation features on public demo instances.

    Cases, the watchlist and complaint reports can carry real complainant
    names, complaint references and investigation notes. The app has no user
    accounts or isolation, so on a publicly shared deployment these endpoints
    are disabled entirely via PUBLIC_DEMO=true.
    """
    if request.app.state.settings.public_demo:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Case, watchlist and complaint-report features are disabled on this public demo instance.",
                "details": {"public_demo": True},
            },
        )


#: One promise on both deployments. The demo used to add that the store was not
#: guaranteed and a deploy could wipe saved cases; that was untrue - the store is
#: Postgres and a saved case has outlived ten builds - and it argued against the
#: button it sat beside. Retention policy elsewhere is a product decision.
SAVE_PROMISE_REAL = "It is saved to your account until you delete it, and only you can read it."
SAVE_PROMISE_DEMO = SAVE_PROMISE_REAL


#: The refusal a signed-out visitor gets. It ends with the same sentence the panel
#: prints, because both describe one fact: what saving means on this instance.
DEMO_CASES_OFF = "Sign in to save or open a case. " + SAVE_PROMISE_DEMO


def case_account(request: Request) -> dict[str, Any]:
    """Who may use cases: a signed-in account, on the demo or off it.

    The demo flag used to switch cases off for everybody, because the store had
    no owners and a case could carry a complainant's name. Now that a case
    belongs to the account that saved it, the flag means what the copy says: off
    for a visitor who has not signed in, on for one who has.

    Order matters. A signed-out visitor on the demo is told the feature is off
    rather than told to sign in, because signing in is not what turns it on for
    them; and off the demo they are told to sign in, because nothing else is
    missing.
    """

    account = current_account(request)
    settings = getattr(request.app.state, "settings", None)
    if account is not None:
        return account
    if settings is not None and bool(getattr(settings, "public_demo", False)):
        raise HTTPException(status_code=403, detail={"message": DEMO_CASES_OFF, "details": {"public_demo": True}})
    raise HTTPException(
        status_code=401,
        detail={"message": "Sign in to save or open a case", "details": {}},
    )


@router.get("/demo-status")
def demo_status(request: Request) -> dict[str, object]:
    """What this instance is, and what saving means on it.

    The panel and the API's refusal used to describe the same fact in two
    different sentences on one screen. The sentence now comes from here, so the
    page prints the server's words rather than its own opinion of them.
    """

    public_demo = bool(request.app.state.settings.public_demo)
    return {
        "public_demo": public_demo,
        "save_promise": SAVE_PROMISE_DEMO if public_demo else SAVE_PROMISE_REAL,
    }


@router.post("/signup", status_code=201)
async def signup(
    payload: SignupRequest,
    request: Request,
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """Optional updates-list signup.

    Intentionally open in demo mode: it is an optional email box for
    visitors who want Skelf updates, not a gate in front of the demo.
    """
    if signup_rate_limited(client_address(request)):
        raise HTTPException(
            status_code=429,
            detail={"message": "Too many signups from this connection just now. Try again in a few minutes."},
        )
    try:
        return await run_in_threadpool(analytics.add_signup, email=payload.email, consent=payload.consent)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"message": "Enter a valid email address."}) from exc


@router.post("/enquiry", status_code=201)
async def enquiry(
    payload: EnquiryRequest,
    request: Request,
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """A contact message from the landing page.

    Stored in the same database as the signups so nothing depends on a mail
    client being set up. Open like the signup box, but capped in length and
    rate-limited per address, because it is the one endpoint that writes text
    a stranger composed.
    """
    if payload.company:
        return {"ok": True}
    client_ip = client_address(request)
    if enquiry_rate_limited(client_ip):
        raise HTTPException(
            status_code=429,
            detail={"message": "Too many messages from this address just now. Try again in a few minutes."},
        )
    if (
        len(payload.name) > MAX_ENQUIRY_NAME
        or len(payload.email) > MAX_ENQUIRY_EMAIL
        or len(payload.message) > MAX_ENQUIRY_MESSAGE
    ):
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"Keep the name under {MAX_ENQUIRY_NAME} characters, the email under "
                    f"{MAX_ENQUIRY_EMAIL} and the message under {MAX_ENQUIRY_MESSAGE}."
                )
            },
        )
    try:
        return await run_in_threadpool(
            analytics.add_enquiry,
            name=payload.name,
            email=payload.email,
            message=payload.message,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "Enter a name, a valid email address and a message."},
        ) from exc


@router.get("/enquiries")
async def list_enquiries(
    request: Request,
    key: str | None = Query(None),
    format: str = Query("json", pattern="^(json|csv)$"),
    analytics: AnalyticsStore = Depends(get_analytics),
) -> object:
    """Private export of the landing-page contact messages."""
    require_admin(request, key)
    if format == "csv":
        csv_text = await run_in_threadpool(analytics.enquiries_csv)
        return PlainTextResponse(csv_text, media_type="text/csv")
    enquiries = await run_in_threadpool(analytics.list_enquiries)
    return {"enquiries": enquiries, "count": len(enquiries)}


@router.post("/tier-switch", status_code=201)
async def request_tier_switch(
    payload: TierSwitchRequest,
    request: Request,
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """Switch an account onto a paid tier for the beta.

    Free during beta in exchange for telling us who you are and what case you
    are on. What it unlocks today is the daily cap and a direct line to us:
    passes two and three, the signer read, exports and saved cases are not built
    yet, and this endpoint does not pretend otherwise.
    """

    global _lifted_loaded

    tier = (payload.tier or "").strip().lower()
    if tier not in TIER_SWITCH_TIERS:
        raise HTTPException(
            status_code=422,
            detail={"message": "That is not one of the tiers.", "details": {"tiers": list(TIER_SWITCH_TIERS)}},
        )
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail={"message": "A name is needed so we know who we are replying to."})
    if not payload.consent:
        raise HTTPException(
            status_code=422,
            detail={"message": "The consent line has to be agreed to before the request is stored."},
        )
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(
            status_code=401,
            detail={
                "message": "Sign in first: beta access is attached to an account, not to an email address.",
                "details": {"sign_in": True},
            },
        )
    user = await run_in_threadpool(user_for_token, request.app.state.settings, token)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"message": "That session has expired. Sign in again and the request will go through.",
                    "details": {"sign_in": True}},
        )
    account_key = "account:" + hashlib.sha256(token.encode()).hexdigest()[:16]
    record = await run_in_threadpool(
        analytics.add_tier_switch,
        account_key=account_key,
        email=user["email"],
        name=name[:MAX_SWITCH_NAME],
        organisation=(payload.organisation or "").strip()[:MAX_SWITCH_ORGANISATION],
        tier=tier,
        case_note=(payload.case_note or "").strip()[:MAX_SWITCH_NOTE],
    )
    _lifted_accounts.add(account_key)
    _lifted_loaded = True
    analytics.safe_record_event("tier_switch")
    return {
        "ok": True,
        "tier": tier,
        "email": user["email"],
        "created_at": record.get("created_at"),
        "cap_lifted": True,
        "unlocks": "No daily cap, and a direct line to the founders. Passes two and three, the signer read, exports and saved cases are not built yet.",
    }


@router.get("/tier-switch/me")
async def my_tier_switch(
    request: Request,
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """What this account holds, so the page can read back what it stored."""

    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail={"message": "Not signed in", "details": {"sign_in": True}})
    account_key = "account:" + hashlib.sha256(token.encode()).hexdigest()[:16]
    switch = await run_in_threadpool(analytics.tier_switch_for, account_key)
    if switch is None:
        return {"signed_in": True, "tier": None, "cap_lifted": False}
    return {
        "signed_in": True,
        "tier": switch["tier"],
        "email": switch["email"],
        "created_at": switch["created_at"],
        "cap_lifted": True,
    }


@router.delete("/tier-switch/me")
async def delete_my_tier_switch(
    request: Request,
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """Delete this account's switch, which is what the consent line promises."""

    global _lifted_loaded

    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail={"message": "Not signed in", "details": {"sign_in": True}})
    account_key = "account:" + hashlib.sha256(token.encode()).hexdigest()[:16]
    deleted = await run_in_threadpool(analytics.delete_tier_switch, account_key)
    _lifted_accounts.discard(account_key)
    _lifted_loaded = True
    return {"deleted": deleted, "tier": None, "cap_lifted": False}


@router.get("/tier-switch")
async def tier_switch_report(
    request: Request,
    key: str | None = Query(None),
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """Owner view: how many switched, to what, and who wrote what."""

    require_admin(request, key)
    summary = await run_in_threadpool(analytics.tier_switch_summary)
    switches = await run_in_threadpool(analytics.list_tier_switches)
    return {"summary": summary, "switches": switches}


@router.get("/analytics/summary")
async def analytics_summary(
    request: Request,
    key: str | None = Query(None),
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """Private usage counts: visits, analyses, unique visitors, signups."""
    require_admin(request, key)
    return await run_in_threadpool(analytics.summary)


@router.get("/signups")
async def list_signups(
    request: Request,
    key: str | None = Query(None),
    format: str = Query("json", pattern="^(json|csv)$"),
    analytics: AnalyticsStore = Depends(get_analytics),
) -> object:
    """Private export of the updates list, as JSON or CSV."""
    require_admin(request, key)
    if format == "csv":
        csv_text = await run_in_threadpool(analytics.signups_csv)
        return PlainTextResponse(csv_text, media_type="text/csv")
    signups = await run_in_threadpool(analytics.list_signups)
    return {"signups": signups, "count": len(signups)}


def parse_optional_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    return datetime.fromisoformat(trimmed)


PROCESS_STARTED_AT = datetime.now(timezone.utc).isoformat()


@router.get("/health")
def health(
    response: Response,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
) -> dict[str, object]:
    state = _trace_state_snapshot()
    # How many wallet-history rows this instance can see. It leaks nothing and
    # it answers the question the cache exists to answer - is it storing rows,
    # and are they still there after a restart - in one request, without a log
    # or an admin key.
    try:
        provider = getattr(analyzer, "wallet_history", None)
        cache = getattr(provider, "cache", None)
        state["history_cache_rows"] = int(cache.count()) if cache is not None else None
        state["history_cache_backend"] = getattr(cache, "backend", None)
    except Exception as exc:  # noqa: BLE001 - a diagnostic must never fail the health check
        state["history_cache_rows"] = None
        state["history_cache_error"] = type(exc).__name__
    # The commit this process is running. The keep-warm job waits for this to
    # change before it warms, so a deploy is warmed against the build that will
    # serve visitors rather than against the instance it is replacing.
    state["build"] = BUILD_ID or None
    # Two instances can answer while a deploy rolls, and a build id alone cannot
    # tell them apart. The start time can.
    state["process_started_at"] = PROCESS_STARTED_AT
    if state["status"] == "stuck":
        # A process that is up but cannot serve anyone is not healthy. The
        # budget means this should never be reached; if it is, the instance is
        # the problem and a restart is the right answer.
        response.status_code = 503
    return state


@router.get("/chains")
def list_chains() -> dict[str, object]:
    return {"chains": describe_chains()}


@router.get("/exchanges")
def list_exchanges(
    chain: str | None = Query(None),
    analyzer: FlowAnalyzer = Depends(get_analyzer),
) -> dict[str, object]:
    """The labelled wallets this instance knows, by chain.

    Read-only and already public: every address is a tag or a listing a public
    source published, recorded with the URL it came from and the date it was
    read. The page needs the names so a freeze request can be addressed to the
    exchange that actually received the funds, and the kind so a mixer, a bridge
    or a sanctioned address is not mistaken for one.
    """
    registry = analyzer.exchange_registry
    entries = registry.listing(chain)
    return {
        "as_of": registry.as_of,
        "count": len(entries),
        "kinds": registry.kinds(),
        "exchanges": entries,
    }



def _check_window(from_block: int, to_block: object) -> None:
    """A reversed window is a typo, not a big case.

    FROM 16905894, TO 16905890 used to fall through to the client's generic
    "the demo server did not answer" line, so a buyer shrank the range, got the
    same message, and concluded the product was broken. The window is checked
    before anything is read, and the sentence says which way round it is.
    """

    if not isinstance(to_block, int):
        return
    if int(to_block) >= int(from_block):
        return
    raise HTTPException(
        status_code=422,
        detail={
            "message": (
                f"The from block is after the to block: {int(from_block):,} comes after {int(to_block):,}. "
                "Swap the two, or set the to block to latest."
            ),
            "details": {"from_block": int(from_block), "to_block": int(to_block)},
        },
    )

@router.get("/analyze", response_model=SankeyPayload)
async def analyze_get(
    target: str = Query(..., min_length=34, max_length=66),
    from_block: int = Query(..., ge=0),
    to_block: str = Query("latest"),
    max_depth: int = Query(2, ge=0, le=4),
    narrow_window_seconds: float = Query(24.0, ge=0, le=1200),
    analysis_profile: AnalysisProfile = Query("incident_response"),
    chain: str = Query("ethereum"),
    max_total_logs: int | None = Query(None, ge=1, le=100_000),
    use_cache: bool = Query(True),
    incident_started_at: str | None = Query(None),
    complaint_received_at: str | None = Query(None),
    http_request: Request = None,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    analytics: AnalyticsStore = Depends(get_analytics),
) -> SankeyPayload:
    try:
        request = AnalyzeRequest(
            target=target,
            from_block=from_block,
            to_block=to_block,
            max_depth=max_depth,
            narrow_window_seconds=narrow_window_seconds,
            analysis_profile=analysis_profile,
            chain=chain,
            max_total_logs=max_total_logs,
            use_cache=use_cache,
            incident_started_at=parse_optional_datetime(incident_started_at),
            complaint_received_at=parse_optional_datetime(complaint_received_at),
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "Invalid analysis request", "details": {"errors": exc.errors(include_context=False)}},
        ) from exc
    _check_window(request.from_block, request.to_block)
    return await _run_analysis(analyzer, request, analytics=analytics, http_request=http_request)


@router.post("/analyze", response_model=SankeyPayload)
async def analyze_post(
    request: AnalyzeRequest,
    http_request: Request = None,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    analytics: AnalyticsStore = Depends(get_analytics),
) -> SankeyPayload:
    _check_window(request.from_block, request.to_block)
    return await _run_analysis(analyzer, request, analytics=analytics, http_request=http_request)


# One trace at a time on a shared demo instance. The free instance is one
# process, and a long TRON trace holds it for minutes; a second visitor used to
# sit through the proxy's timeout and read a bare 502, which says nothing they
# can act on. A second request now gets a sentence instead. Off outside demo
# mode, where a deployment's own concurrency is its own business.
_demo_trace_slot = threading.Lock()
DEMO_BUSY_MESSAGE = "The demo is busy with another trace. Try again in a couple of minutes."


def _demo_busy_message() -> str:
    """The busy sentence, with how long the running trace has held the slot.

    A client told only "busy" cannot tell a two-second queue from a stuck trace.
    The number is the running time of the trace holding the slot, so the answer
    to "wait or come back" is in the sentence itself.
    """

    started = _trace_state.get("started_at")
    if started is None:
        return DEMO_BUSY_MESSAGE
    running = round(time.monotonic() - float(started), 1)
    budget = _trace_state.get("budget_seconds")
    if budget:
        return (
            f"The demo is busy with another trace, which has been running for {running:.0f} seconds of its "
            f"{int(float(budget))}-second budget. Try again in a couple of minutes."
        )
    return f"The demo is busy with another trace, running for {running:.0f} seconds. Try again in a couple of minutes."
# What the health check reads. A liveness probe that only proves the process is
# up stayed green through eight minutes of every visitor being turned away, so
# the trace state is part of the answer now: idle, running inside its budget, or
# running past it, which is the case a restart is the right response to.
_trace_state: dict[str, object] = {"started_at": None, "target": None, "chain": None, "budget_seconds": None}


def _trace_state_snapshot() -> dict[str, object]:
    started = _trace_state.get("started_at")
    if started is None:
        return {"status": "ok", "busy": False}
    running = round(time.monotonic() - float(started), 1)
    budget = _trace_state.get("budget_seconds")
    over = bool(budget) and running > float(budget) + 5
    return {
        "status": "stuck" if over else "busy",
        "busy": True,
        "running_seconds": running,
        "budget_seconds": budget,
        "chain": _trace_state.get("chain"),
    }


def _child_request_payload(request: AnalyzeRequest) -> dict:
    """The request as the child can read it back.

    A plain dump carries derived keys (target_type among them) that the request
    forbids as input; the first version of this killed the child on one of them
    before it read a single transfer.
    """

    return {
        name: value
        for name, value in request.model_dump(mode="json").items()
        if name in AnalyzeRequest.model_fields
    }


def _stop_child(proc: "multiprocessing.process.BaseProcess") -> None:
    """Make sure the analysis process is gone, whatever state it is in."""

    if proc.is_alive():
        proc.terminate()
        proc.join(5)
    if proc.is_alive():
        proc.kill()
        proc.join(2)
    else:
        proc.join(1)


def _analyze_in_child(request_payload: dict, budget_seconds: float, conn: Any) -> None:
    """Run one analysis in a process the parent can kill.

    A thread cannot be stopped from outside. The overrun this exists for happens
    inside a provider call whose retry loop and limiter wait know nothing about
    our clock, so every check we added around it was a label: the run kept the
    demo's only slot for minutes past its budget. A process can be terminated,
    so the parent enforces the budget whatever the library is doing.
    """

    try:
        from app.core.config import Settings
        from app.services.pipeline import AnalysisBudget, FlowAnalyzer

        if os.environ.get("SKELF_ANALYSIS_TEST_STALL"):
            time.sleep(600)
        analyzer = FlowAnalyzer(Settings.from_env())
        payload = analyzer.analyze(AnalyzeRequest(**request_payload), AnalysisBudget(budget_seconds))
        body = payload.model_dump(mode="json") if hasattr(payload, "model_dump") else payload
        conn.send(("ok", body))
    except AnalyzerError as exc:
        conn.send(("error", exc.status_code, exc.message, exc.details))
    except BaseException as exc:  # noqa: BLE001 - reported to the parent, not to the visitor
        import traceback

        logger.error("analysis child crashed: %s: %s\n%s", type(exc).__name__, exc, traceback.format_exc())
        conn.send(("crash", f"{type(exc).__name__}: {exc}"))
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - closing a pipe that is already gone is fine
            pass


async def _analyze_with_deadline(analyzer: FlowAnalyzer, request: AnalyzeRequest, budget_seconds: float) -> SankeyPayload:
    """Run the analysis in a child process and kill it at the budget.

    The parent owns the clock. When the child has not answered by the budget it
    is terminated, the slot is released by the caller, and the visitor gets a
    504 that says the trace was too large and what to narrow. Nothing inside
    the child - a provider retry loop, a limiter wait, a socket timeout - can
    keep the demo past its budget, because the process is gone.
    """

    # A cached answer is read here, not in the child: the child exists to be
    # killable while a walk is running, and a hit runs nothing. Spawning it to
    # read one SQLite row cost the demo about fifteen seconds per visitor.
    cached = analyzer.cached(request)
    if cached is not None:
        return cached

    # The child stops its own walk before the parent stops waiting for it. A walk
    # that ends at the same instant the wait does returns its partial trace to
    # nobody: cream, five blocks, was killed at 90.4s having read a whole case.
    walk_seconds = max(5.0, round(budget_seconds * 0.75, 1))
    if os.environ.get("SKELF_ANALYSIS_INPROCESS"):
        # Test and single-user paths only: this is the shape that could not be
        # stopped, so it is never what the public demo runs.
        return analyzer.analyze(request, AnalysisBudget(walk_seconds))

    context = multiprocessing.get_context("spawn")
    parent_conn, child_conn = context.Pipe(duplex=False)
    # Only the fields the model accepts as input: a dump carries derived keys
    # (target_type among them) that the request forbids, and the child died on
    # one before it read a single transfer.
    request_payload = _child_request_payload(request)
    proc = context.Process(
        target=_analyze_in_child,
        args=(request_payload, walk_seconds, child_conn),
        daemon=True,
    )
    try:
        proc.start()
    except Exception:  # noqa: BLE001 - a platform that cannot start a process still gets an answer
        child_conn.close()
        parent_conn.close()
        return analyzer.analyze(request, AnalysisBudget(walk_seconds))
    child_conn.close()
    try:
        ready = await run_in_threadpool(parent_conn.poll, budget_seconds)
        if not ready:
            raise AnalysisTimeoutError(
                f"This trace was too large for the demo: it passed its {int(budget_seconds)}-second budget and was "
                "stopped. Narrow the block window, lower the trace depth, or start from a smaller wallet.",
                details={"stage": "the whole analysis", "budget_seconds": int(budget_seconds), "stopped": "process terminated"},
            )
        message = parent_conn.recv()
    except EOFError as exc:
        raise HTTPException(status_code=500, detail={"message": "The analysis stopped without an answer.", "details": {}}) from exc
    finally:
        _stop_child(proc)
        parent_conn.close()

    if message[0] == "ok":
        return SankeyPayload.model_validate(message[1])
    if message[0] == "error":
        raise HTTPException(status_code=int(message[1]), detail={"message": message[2], "details": message[3]})
    logger.error("analysis child reported: %s", message[1] if len(message) > 1 else message)
    raise HTTPException(status_code=500, detail={"message": "The analysis stopped unexpectedly.", "details": {}})


#: The internal sentence the log reader raises when a provider refuses a range.
LOG_RANGE_REFUSAL_MARKER = "could not return transfer logs for this block range"


def log_range_refusal_message(details: dict[str, Any] | None, request: Any) -> str:
    """What a buyer reads when the provider will not serve the window.

    Three things, in this order: what happened, whose limit it was, and the one
    thing that fixes it. It must not read as though the address or the case is
    wrong. And when this deployment chose the window - a trace that asked for the
    latest block gets one built from the head of the chain - the sentence says so,
    because telling someone to narrow a window they did not pick is a small
    dishonesty and they will notice.

    No number is offered as the provider's cap: it varies by provider and by
    account, and a made-up threshold is the kind of figure a reader repeats.
    """

    details = details or {}
    start = details.get("from_block")
    end = details.get("to_block")
    span = f"blocks {start} to {end}" if start is not None and end is not None else "that block range"
    message = (
        f"The chain data provider would not return transfer logs for {span}: it limits how many blocks one "
        "request may cover, and this window is wider than that limit. Narrow the From and To blocks and run it "
        "again. Nothing about the address or the case is wrong; the provider will not serve a range that wide "
        "in one request."
    )
    if str(getattr(request, "to_block", "")) == "latest":
        message += (
            f" The window was not yours to choose: this trace asked for the latest block, and the app built "
            f"{span} from the head of the chain."
        )
    return message


async def _run_analysis(
    analyzer: FlowAnalyzer,
    request: AnalyzeRequest,
    *,
    analytics: AnalyticsStore | None = None,
    http_request: Request | None = None,
) -> SankeyPayload:
    settings = getattr(analyzer, "settings", None)
    # A spent allowance is answered before anything is read: the trace cannot
    # succeed, and every attempt still spends a provider call.
    spent = quota_guard.spent_provider()
    if spent:
        raise HTTPException(
            status_code=429,
            detail={"message": QUOTA_SPENT_MESSAGE, "details": {"provider": spent}},
            headers={"Retry-After": "900"},
        )
    guarded = bool(getattr(settings, "public_demo", False))
    if guarded and http_request is not None and analyze_rate_limited(client_address(http_request)):
        raise HTTPException(
            status_code=429,
            detail={
                "message": (
                    f"That is {ANALYZE_MAX_PER_WINDOW} traces in a minute from this connection. Each trace "
                    "spends the app's free provider allowance and a cache miss holds the server for about a "
                    "minute, so the limit keeps the allowance available to everyone. Try again in a minute."
                ),
                "details": {"window_seconds": ANALYZE_WINDOW_SECONDS, "limit": ANALYZE_MAX_PER_WINDOW},
            },
            headers={"Retry-After": "60"},
        )
    # The published allowance, counted where the trace is actually let through:
    # a refusal here costs no provider call, which is the whole point of it.
    if http_request is not None:
        daily_key = daily_trace_key(http_request)
        if daily_key.startswith("account:") and trace_exempt(
            daily_key, http_request.cookies.get(COOKIE_NAME), settings
        ):
            daily_key = ""
        if daily_key and daily_key.startswith("account:") and daily_key not in _lifted_accounts:
            global _lifted_loaded
            if not _lifted_loaded:
                store = getattr(http_request.app.state, "analytics", None)
                if store is not None:
                    _lifted_accounts.update(store.lifted_account_keys())
                    _lifted_loaded = True
        if daily_key and daily_trace_exhausted(daily_key):
            raise HTTPException(
                status_code=429,
                detail={
                    "message": (
                        f"The free trace is {FREE_TRACES_PER_DAY} traces a day, and this "
                        f"{'account' if daily_key.startswith('account:') else 'connection'} has used them. "
                        "The free trace is the whole free product: pass one at any case size, the exit hop, the "
                        "flow it can see, and a plain sentence naming what was not read. A Case Pass, Investigator "
                        "or Firm tier lifts the daily limit, and the ladder is at https://skelf.vercel.app/pricing."
                    ),
                    "details": {
                        "limit": FREE_TRACES_PER_DAY,
                        "window_seconds": DAILY_WINDOW_SECONDS,
                        "pricing": "https://skelf.vercel.app/pricing",
                    },
                },
                headers={"Retry-After": str(daily_trace_retry_after(daily_key))},
            )
    held = guarded and _demo_trace_slot.acquire(blocking=False)
    if guarded and not held:
        raise HTTPException(
            status_code=503,
            detail={"message": _demo_busy_message(), "details": {"public_demo": True}},
            headers={"Retry-After": "120"},
        )
    budget_seconds = float(getattr(settings, "analysis_timeout_seconds", 120) or 120)
    # The walk gets less than the request does, on purpose. A walk that stops at
    # the same instant the caller gives up returns its partial trace to nobody,
    # which is the failure this whole guard exists to remove: at three quarters
    # of the budget there is room left to build and send the answer.
    walk_seconds = max(5.0, round(budget_seconds * 0.75, 1))
    if held:
        _trace_state.update(
            {
                "started_at": time.monotonic(),
                "target": request.target,
                "chain": request.chain,
                "budget_seconds": walk_seconds,
            }
        )
    try:
        payload = await _analyze_with_deadline(analyzer, request, budget_seconds)
    except ProviderQuotaError as exc:
        quota_guard.note_spent(exc.provider)
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "details": exc.details},
            headers={"Retry-After": "900"},
        ) from exc
    except AnalyzerError as exc:
        message = exc.message
        if LOG_RANGE_REFUSAL_MARKER in message:
            message = log_range_refusal_message(exc.details, request)
        raise HTTPException(status_code=exc.status_code, detail={"message": message, "details": exc.details}) from exc
    finally:
        # The slot comes back here on every path: success, an error, a
        # cancellation. The process it guarded is already gone by now, because
        # the runner kills it before it returns or raises.
        if held:
            _trace_state.update({"started_at": None, "target": None, "chain": None, "budget_seconds": None})
            _demo_trace_slot.release()
    # The allowance is spent here, on a trace that was actually walked. A request
    # answered from the analysis cache never reaches this line, which is what the
    # sentence "three traces a day" promises: re-reading your own case is free.
    if http_request is not None and daily_key:
        status = getattr(getattr(payload, "metadata", None), "cache_status", "miss")
        if status != "hit":
            daily_trace_spend(daily_key)
    if analytics is not None:
        visitor = None
        if http_request is not None:
            visitor = analytics.visitor_hash(
                http_request.client.host if http_request.client else None,
                http_request.headers.get("user-agent"),
            )
        analytics.safe_record_event(EVENT_ANALYSIS, visitor_hash=visitor)
    return payload

def current_account(request: Request) -> dict[str, Any] | None:
    """The account behind the session cookie, or None. Never raises.

    The cookie holds a refresh token, so this costs one call to the identity
    provider. It is used by the case routes, which must answer 404 rather than
    403 for someone else's id: a reader who is not the owner learns nothing about
    whether the case exists.
    """

    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        return None
    try:
        return user_for_token(settings, token)
    except Exception:  # noqa: BLE001 - a failed lookup is nobody, not a crash
        return None


def require_account(request: Request) -> dict[str, Any]:
    account = current_account(request)
    if account is None:
        raise HTTPException(
            status_code=401,
            detail={"message": "Sign in to save or open a case", "details": {}},
        )
    return account


#: A carried payload is the visitor's own trace, not a file upload. This cap is
#: generous enough for any case the demo can produce and small enough that a
#: crafted body cannot fill the store.
MAX_CARRIED_PAYLOAD_BYTES = 4_000_000


def _carried_payload(payload: SankeyPayload, request: AnalyzeRequest) -> SankeyPayload:
    """The trace the visitor kept, checked against the request it came from.

    A saved case is a record of what someone saw. Storing a payload the client
    sent is only honest if it is the trace for the request beside it, so the
    chain, the target and the window are compared before it is stored. The
    payload is not re-analysed: that was the defect, because a re-run can read a
    different window and return different numbers.
    """

    meta = payload.metadata
    if meta.chain != request.chain or str(meta.target).lower() != str(request.target).lower():
        raise HTTPException(
            status_code=422,
            detail={
                "message": "That trace is for a different chain or wallet than the request beside it.",
                "details": {"payload_target": meta.target, "request_target": request.target},
            },
        )
    requested_from = meta.requested_from_block if meta.requested_from_block is not None else meta.from_block
    if int(requested_from) != int(request.from_block):
        raise HTTPException(
            status_code=422,
            detail={
                "message": "That trace was read from a different starting block than the request beside it.",
                "details": {"payload_from_block": requested_from, "request_from_block": request.from_block},
            },
        )
    requested_to = meta.requested_to_block if meta.requested_to_block is not None else meta.to_block
    if request.to_block != "latest" and requested_to != "latest" and int(requested_to) != int(request.to_block):
        raise HTTPException(
            status_code=422,
            detail={
                "message": "That trace was read to a different block than the request beside it.",
                "details": {"payload_to_block": requested_to, "request_to_block": request.to_block},
            },
        )
    if len(payload.model_dump_json()) > MAX_CARRIED_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail={"message": "That trace is too large to save.", "details": {}},
        )
    return payload


@router.post("/cases", response_model=CaseSummary, status_code=201)
async def create_case(
    body: CaseCreateRequest,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    account: dict[str, Any] = Depends(case_account),
) -> CaseSummary:
    payload = (
        _carried_payload(body.payload, body.request)
        if body.payload is not None
        else await _run_analysis(analyzer, body.request)
    )
    # The stored request keeps the window the case actually ran on, not the one it
    # was asked for. "latest" meant "whatever the tip is now" when somebody pressed
    # go; the case that resulted has a real window, and replaying the request as
    # written would read a different one and call it the same case - or, once the
    # window is wide enough, be refused by the provider outright.
    resolved_request = body.request.model_copy(
        update={
            "from_block": int(payload.metadata.from_block),
            "to_block": int(payload.metadata.to_block),
        }
    )
    record = analyzer.cases.create(
        name=body.name,
        request=resolved_request,
        payload=payload,
        owner_email=str(account["email"]),
        owner_provider=str(account.get("provider") or ""),
        notes=body.notes,
    )
    return record


@router.get("/cases", response_model=list[CaseSummary])
def list_cases(
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    account: dict[str, Any] = Depends(case_account),
) -> list[CaseSummary]:
    return analyzer.cases.list(str(account["email"]))


@router.get("/cases/{case_id}", response_model=CaseRecord)
def get_case(
    case_id: str,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    account: dict[str, Any] = Depends(case_account),
) -> CaseRecord:
    record = analyzer.cases.get(case_id, str(account["email"]))
    if record is None:
        raise HTTPException(status_code=404, detail={"message": "Case not found", "details": {"case_id": case_id}})
    return record


@router.post("/cases/{case_id}/outcome", response_model=CaseOutcome)
def record_case_outcome(
    case_id: str,
    body: CaseOutcome,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    account: dict[str, Any] = Depends(case_account),
) -> CaseOutcome:
    """Record what the case turned out to be.

    The judgement belongs to the person who worked the case, and it is stored
    with the case rather than in a table of its own: the corpus reads it back
    beside the trace it describes.
    """

    stored = analyzer.cases.record_outcome(case_id, str(account["email"]), body)
    if stored is None:
        raise HTTPException(status_code=404, detail={"message": "Case not found", "details": {"case_id": case_id}})
    return stored


@router.delete("/cases/{case_id}")
def delete_case(
    case_id: str,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    account: dict[str, Any] = Depends(case_account),
) -> dict[str, object]:
    if not analyzer.cases.delete(case_id, str(account["email"])):
        raise HTTPException(status_code=404, detail={"message": "Case not found", "details": {"case_id": case_id}})
    return {"deleted": True, "case_id": case_id}

@router.post("/complaint-report", response_model=ComplaintPackage)
async def complaint_report(
    body: ComplaintReportRequest,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    _: None = Depends(require_not_demo),
) -> ComplaintPackage:
    payload = await _run_analysis(analyzer, body.request)
    return build_complaint_package(
        payload,
        complainant_name=body.complainant_name,
        complaint_reference=body.complaint_reference,
        registry=analyzer.exchange_registry,
    )


@router.post("/watchlist", response_model=WatchlistEntry, status_code=201)
def add_watch(
    body: WatchlistCreateRequest,
    analyzer: FlowAnalyzer = Depends(get_analyzer),
    _: None = Depends(require_not_demo),
) -> WatchlistEntry:
    return analyzer.watchlist.add(chain=body.chain, address=body.address, label=body.label)


@router.get("/watchlist", response_model=list[WatchlistEntry])
def list_watchlist(analyzer: FlowAnalyzer = Depends(get_analyzer), _: None = Depends(require_not_demo)) -> list[WatchlistEntry]:
    return analyzer.watchlist.list()


@router.delete("/watchlist/{watch_id}")
def delete_watch(watch_id: str, analyzer: FlowAnalyzer = Depends(get_analyzer), _: None = Depends(require_not_demo)) -> dict[str, object]:
    if not analyzer.watchlist.delete(watch_id):
        raise HTTPException(status_code=404, detail={"message": "Watch not found", "details": {"watch_id": watch_id}})
    return {"deleted": True, "watch_id": watch_id}


@router.post("/watchlist/check")
async def check_watchlist(analyzer: FlowAnalyzer = Depends(get_analyzer), _: None = Depends(require_not_demo)) -> dict[str, object]:
    scanner = WatchlistScanner(analyzer.watchlist, analyzer.client_for)
    try:
        return await run_in_threadpool(scanner.check_all)
    except AnalyzerError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"message": exc.message, "details": exc.details}) from exc


@router.get("/watchlist/alerts", response_model=list[WatchlistAlert])
def list_watchlist_alerts(analyzer: FlowAnalyzer = Depends(get_analyzer), _: None = Depends(require_not_demo)) -> list[WatchlistAlert]:
    return analyzer.watchlist.list_alerts()


@router.get("/token-check")
async def token_check(
    address: str = Query(..., min_length=1, max_length=128),
    chain: str = Query("ethereum"),
    http_request: Request = None,
    checker: TokenChecker = Depends(get_token_checker),
    analytics: AnalyticsStore = Depends(get_analytics),
) -> dict[str, object]:
    """Free token identity check: is this contract the token its ticker claims?

    Stateless and open on purpose. There is no case to load and no account to
    make, because the people this is for - a complainant, a police officer
    reading a screenshot, someone in a scam-report group - have an address and
    nothing else. It stays available on the public demo instance for the same
    reason.
    """
    try:
        result = await run_in_threadpool(checker.check, chain, address)
    except AnalyzerError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"message": exc.message, "details": exc.details},
        ) from exc
    visitor = None
    if http_request is not None:
        visitor = analytics.visitor_hash(
            http_request.client.host if http_request.client else None,
            http_request.headers.get("user-agent"),
        )
    analytics.safe_record_event(EVENT_TOKEN_CHECK, visitor_hash=visitor)
    return result.to_payload()


@router.get("/token-check/protected")
def token_check_protected(chain: str | None = Query(None)) -> dict[str, object]:
    """The contracts the check compares against, so the scope is public."""
    entries = [token for token in PROTECTED_TOKENS if chain is None or token.chain == chain]
    return {
        "count": len(entries),
        "tokens": [
            {
                "chain": token.chain,
                "chain_display": chain_label(token.chain),
                "address": token.address,
                "symbol": token.symbol,
                "name": token.name,
                "decimals": token.decimals,
                "note": token.note,
            }
            for token in entries
        ],
    }
