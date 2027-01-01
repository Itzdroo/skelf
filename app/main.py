from __future__ import annotations

import logging
import os
import re
import threading
import time
from uuid import uuid4

import requests

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.auth import router as auth_router
from app.api.routes import router
from app.core.config import STATIC_DIR, Settings
from app.core.logging_config import configure_structured_logging, request_id_context
from app.services.alchemy_reread_probe import start_reread_probe
from app.services.analytics import EVENT_VISIT, AnalyticsStore
from app.services.model_gate import require_model
from app.services.pipeline import AnalysisBudget, FlowAnalyzer
from app.services.token_check import TokenChecker


logger = logging.getLogger(__name__)

# A first-time buyer hits these before anything else works, so they are written
# as sentences about the case rather than as field names and lengths. "target:
# String should have at least 34 characters" names our internal field and tells
# someone who has never seen the tool nothing about what to paste.
_TARGET_SENTENCE = (
    "That does not look like an address or a transaction hash. An Ethereum address starts with 0x and is "
    "42 characters; a transaction hash starts with 0x and is 66."
)


def _plain_validation_message(exc: RequestValidationError) -> tuple[str, dict]:
    errors = exc.errors()
    for error in errors:
        where = [str(part) for part in error.get("loc", ()) if part not in ("body", "query", "path")]
        field = where[0] if where else ""
        if field == "target":
            return _TARGET_SENTENCE, {"field": "target"}
        if field in {"from_block", "to_block"}:
            return (
                f"The {field.replace('_', ' ')} is not a block number. Paste the block number as digits, "
                "or set the to block to latest.",
                {"field": field},
            )
    first = errors[0] if errors else {}
    where = [str(part) for part in first.get("loc", ()) if part not in ("body", "query", "path")]
    label = where[0].replace("_", " ") if where else "the request"
    return f"That {label} value is not valid: {first.get('msg', 'check it and try again')}.", {"field": label}




def _probe_transfer_history(url: str) -> None:
    """One startup check: can the configured RPC endpoint serve transfer history?

    Logs a single line with the outcome. The endpoint and its key are never
    logged, and an error is reported by class or code rather than by message,
    because the message can carry the URL.
    """

    if "alchemy" not in (url or "").lower():
        logger.info("alchemy_history_probe skipped=not_alchemy")
        return
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "alchemy_getAssetTransfers",
        "params": [
            {
                "fromBlock": "0x0",
                "toBlock": "latest",
                "contractAddresses": ["0xdAC17F958D2ee523a2206206994597C13D831ec7"],
                "category": ["erc20"],
                "maxCount": "0x2",
                "withMetadata": False,
            }
        ],
    }
    try:
        response = requests.post(url, json=payload, timeout=25)
        body = response.json()
    except Exception as exc:  # a probe must never break boot
        logger.info("alchemy_history_probe ok=false reason=%s", type(exc).__name__)
        return
    error = body.get("error") or {}
    if error:
        logger.info(
            "alchemy_history_probe ok=false reason=rpc_error code=%s http=%s",
            error.get("code"),
            getattr(response, "status_code", "?"),
        )
        return
    result = body.get("result") or {}
    transfers = result.get("transfers") or []
    logger.info(
        "alchemy_history_probe ok=true transfers=%s page_key=%s",
        len(transfers),
        bool(result.get("pageKey")),
    )


def _start_history_probe(url: str) -> None:
    """Run the probe off the boot path so startup is not delayed by it."""

    thread = threading.Thread(target=_probe_transfer_history, args=(url,), daemon=True)
    thread.start()


# The cases the landing page and the outreach point at. Warming them at boot is
# what turns the first visitor's wait from a full trace into a cache hit, and the
# cache is in the database now, so a restart no longer throws the warmth away.
#
# The TRON case is the Kyrrex theft of 1 July 2024: the hot wallet TVjwYFzw...
# paid 7,925,454.140749 USDT to TLAD2m71..., a wallet the published record names
# as the attacker, and the whole balance left it again inside the same window.
# Its window is 201 blocks, the same length as the Ethereum one's five, because
# TRON blocks are three seconds and the theft and the dispersal are five minutes
# apart. Both cases run without a labelled profile, so the case file a visitor
# prints is the defaulted run they would have got themselves.
DOCUMENTED_CASES = (
    {
        "target": "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea",
        "chain": "ethereum",
        "from_block": 16905890,
        "to_block": 16905894,
        "max_depth": 2,
        "analysis_profile": "incident_response",
    },
    {
        "target": "TVjwYFzwVxL7VWhpHJYNBsF8Pv79eDsoqF",
        "chain": "tron",
        "from_block": 63061500,
        "to_block": 63061700,
        "max_depth": 2,
        "analysis_profile": "incident_response",
    },
)
DOCUMENTED_CASE = DOCUMENTED_CASES[0]


def _warm_documented_case(analyzer, settings) -> None:
    """Run the documented cases once each, off the boot path, and say how it went."""

    if os.getenv("WARM_DOCUMENTED_CASE", "true").lower() not in {"1", "true", "yes", "on"}:
        logger.info("documented_case_warm skipped=disabled")
        return

    def warm(case: dict) -> None:
        started = time.monotonic()
        try:
            from app.models.schemas import AnalyzeRequest

            request = AnalyzeRequest(**case)
            payload = analyzer.analyze(request, AnalysisBudget(float(settings.analysis_timeout_seconds)))
            logger.info(
                "documented_case_warm ok=1 chain=%s seconds=%.1f cache=%s nodes=%s",
                case["chain"],
                time.monotonic() - started,
                payload.metadata.cache_status,
                payload.metadata.graph_node_count,
            )
        except Exception as exc:  # noqa: BLE001 - a warm that fails must not stop the app
            logger.warning(
                "documented_case_warm ok=0 chain=%s error=%s", case["chain"], type(exc).__name__
            )

    # One thread per case: the TRON trace is slower than the Ethereum one, and a
    # single thread would serialise them and delay the first visitor either way.
    for case in DOCUMENTED_CASES:
        thread = threading.Thread(
            target=warm, args=(case,), name=f"documented-case-warm-{case['chain']}", daemon=True
        )
        thread.start()


def create_app() -> FastAPI:
    configure_structured_logging()
    settings = Settings.from_env()
    # The deployed service sets SKELF_REQUIRE_MODEL=1 and must never serve a
    # case with no ranking. A clone leaves it unset, runs, and says on the page
    # that it does not rank. One code path, one switch.
    require_model(settings.require_model)
    if settings.public_demo:
        # Public demo: hide the auto-generated API docs so the disabled
        # case/watchlist/complaint endpoints are not advertised.
        app = FastAPI(title="Skelf", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    else:
        app = FastAPI(title="Skelf", version="0.1.0")
    app.state.settings = settings
    app.state.analyzer = FlowAnalyzer(settings)
    _warm_documented_case(app.state.analyzer, settings)
    if os.getenv("ALCHEMY_HISTORY_PROBE", "false").lower() in {"1", "true", "yes", "on"}:
        _start_history_probe(settings.ethereum_rpc_url)
    start_reread_probe(settings.ethereum_rpc_url)
    app.state.token_checker = TokenChecker(settings)
    app.state.analytics = AnalyticsStore(
        database_url=settings.database_url,
        sqlite_path=settings.analytics_db_path,
        salt=settings.analytics_salt,
    )
    app.include_router(router)
    app.include_router(auth_router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.middleware("http")
    async def log_request(request: Request, call_next):
        request_id = uuid4().hex
        context_token = request_id_context.set(request_id)
        started_at = time.perf_counter()
        status_code = 500
        request_failed = False
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        except Exception as exc:
            request_failed = True
            logger.error(
                "http_request_failed",
                extra={
                    "event_name": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
                    "error_type": type(exc).__name__,
                },
            )
            raise
        finally:
            if not request_failed:
                logger.info(
                    "http_request_completed",
                    extra={
                        "event_name": "http_request",
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": status_code,
                        "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
                    },
                )
            request_id_context.reset(context_token)




    @app.get("/", include_in_schema=False)
    def index(request: Request) -> HTMLResponse:
        analytics: AnalyticsStore = request.app.state.analytics
        analytics.safe_record_event(
            EVENT_VISIT,
            visitor_hash=analytics.visitor_hash(
                request.client.host if request.client else None,
                request.headers.get("user-agent"),
            ),
        )
        return _page("index.html")

    @app.get("/check", include_in_schema=False)
    def token_check_page() -> HTMLResponse:
        # Deliberately not counted as a visit: the metric that matters for this
        # page is checks run, which the API records.
        return _page("check.html")

    @app.get("/login", include_in_schema=False)
    def login_page() -> HTMLResponse:
        # The landing page for a signed-out visitor. It is a file for the same
        # reason the others are: it is prose and a button, not an app view.
        return _page("login.html")

    @app.get("/settings", include_in_schema=False)
    def settings_page() -> HTMLResponse:
        # The account page: who you are signed in as, and how the app looks. A
        # file, like the others, because it is a form and a paragraph.
        return _page("settings.html")

    @app.get("/subscription", include_in_schema=False)
    def subscription_page() -> HTMLResponse:
        # The tier ladder, and which tier this account is on. It takes no money
        # and gates nothing: the paid tiers are arranged by email.
        return _page("subscription.html")

    @app.get("/methods", include_in_schema=False)
    def methods_page() -> FileResponse:
        # The page that says how each part decides, and what it does not do. It
        # is served as a file because it is prose, not an application view.
        return FileResponse(STATIC_DIR / "methods.html")

    @app.exception_handler(StarletteHTTPException)
    async def _not_found(request: Request, exc: StarletteHTTPException):
        """A wrong address is a page, not a JSON body.

        /pricing, /signin and every other address the app does not serve used to
        answer with {"detail":"Not Found"} as the document, which reads as a
        broken service to anyone who followed an old link. API paths keep their
        JSON: a client parsing /api/... must not be handed HTML.
        """

        if exc.status_code == 404 and not request.url.path.startswith("/api/"):
            return FileResponse(STATIC_DIR / "404.html", status_code=404)
        # Every other HTTP error keeps FastAPI's own handling: its headers matter
        # (a 503 carries Retry-After, which tells a client when to come back) and
        # rebuilding the response here dropped them.
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        message, details = _plain_validation_message(exc)
        return JSONResponse(status_code=422, content={"detail": {"message": message, "details": details}})

    return app


app = create_app()


def _page(name: str) -> HTMLResponse:
    """A page's HTML with the build stamped into it.

    The customer's case file is rendered in their browser from the payload and
    the bundle, so a browser holding yesterday's app.js renders today's payload
    with yesterday's copy - the one way a buyer's own export can go stale. Every
    static reference carries the build, and the page carries it too so the export
    can print what produced it.
    """

    from app.services.persistence import BUILD_ID

    build = BUILD_ID or "dev"
    html = (STATIC_DIR / name).read_text()
    html = re.sub(r'(src|href)="/static/([^"?]+)"', lambda m: f'{m.group(1)}="/static/{m.group(2)}?v={build}"', html)
    html = html.replace("<head>", f'<head>\n    <meta name="skelf-build" content="{build}" />', 1)
    return HTMLResponse(html)
