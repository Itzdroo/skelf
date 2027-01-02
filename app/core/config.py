from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv(override=True)  # always prefer .env over stale session env vars


APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "static"


class Settings(BaseModel):
    ethereum_rpc_url: str = Field(default="http://localhost:8545")
    rpc_timeout_seconds: int = Field(default=20, ge=1, le=120)
    block_chunk_size: int = Field(default=5_000, ge=1, le=100_000)
    max_total_logs: int = Field(default=20_000, ge=1, le=100_000)
    max_trace_addresses: int = Field(default=100, ge=1, le=10_000)
    etherscan_api_key: str | None = None
    #: Extra free JSON-RPC endpoints, tried after the primary and the backup.
    #: Each one is only listed here after it has been probed against the two
    #: calls a trace actually makes - eth_blockNumber and an address-less
    #: eth_getLogs over a block range - because an endpoint that answers the
    #: first and refuses the second is worse than no endpoint at all.
    ethereum_rpc_urls: str | None = None
    etherscan_base_url: str = Field(default="https://api.etherscan.io/api")
    etherscan_calls_per_second: int = Field(default=5, ge=1, le=5)
    cache_enabled: bool = True
    #: The deployed service sets this, so a build without the private ranking
    #: package refuses to start. A clone leaves it unset and runs unranked.
    require_model: bool = False
    cache_ttl_seconds: int = Field(default=900, ge=0)
    persistence_path: Path = Field(default=APP_DIR.parent / "data" / "analyzer_cache.sqlite3")
    public_demo: bool = Field(default=False)
    # Wall-clock ceiling for one analysis. A trace that passes it is aborted at
    # the next stage boundary: on a shared demo one oversized root held the
    # single trace slot for over eight minutes while /api/health stayed green.
    analysis_timeout_seconds: int = Field(default=120, ge=5, le=1800)
    # Logs one analysis may be estimated to need before the walk starts. The
    # estimate comes from one block of the window, so an oversized root is
    # refused in a second rather than after the instance is already stuck.
    analysis_log_budget: int = Field(default=5_000, ge=100, le=100_000)
    analysis_address_budget: int = Field(default=400, ge=10, le=10_000)
    # The estimate that actually protects the trace slot is in seconds, because
    # that is what the slot is made of. Defaults to three quarters of the timeout
    # so a trace that passes the estimate still has room to finish.
    analysis_estimate_seconds: int = Field(default=90, ge=5, le=1800)
    # No provider call is free: the estimate never assumes a round trip faster
    # than this, however quick the three-block probe happened to be.
    analysis_call_seconds: float = Field(default=0.15, ge=0.01, le=5.0)
    # Sign-in. The URL and anon key are public by design: they go in the page, and
    # Row Level Security is what stops one account reading another's rows.
    supabase_url: str = ""
    supabase_anon_key: str = ""
    # A real incident does not fit in five blocks: the WazirX window is 368.
    # The cap now sits at a width that reads one case in one run, and the
    # per-client rate limit is what protects the provider allowance. A
    # window wider than this is still cut, and the report says by how much.
    max_block_range: int = Field(default=400, ge=1, le=100_000)
    # A contract root is read over a window too, and the guard that refused a
    # contract root past 200 blocks refused the WazirX exploit window (368). It
    # now sits at the same width as the general cap; the rate limit is what
    # protects the provider allowance.
    contract_root_max_blocks: int = Field(default=400, ge=10, le=5_000)
    tron_api_url: str = Field(default="https://api.trongrid.io")
    tron_api_key: str | None = None
    tron_max_block_range: int = Field(default=50_000, ge=1, le=1_000_000)
    tron_page_limit: int = Field(default=200, ge=1, le=200)
    # Rows kept per address after a full fetch. When a wallet has more transfers
    # than this in the window the smallest ones are dropped and the drop is
    # reported; the largest transfers are never the ones cut. The default is
    # main's shipped cap; the bound is the branch's wider one.
    tron_max_rows_per_address: int = Field(default=400, ge=1, le=50_000)
    # Pages read per address before giving up (200 rows a page), so one busy
    # wallet cannot stall a trace, and a page-budget stop is reported as such.
    tron_max_pages_per_address: int = Field(default=25, ge=1, le=500)
    tron_max_trace_addresses: int = Field(default=30, ge=1, le=10_000)
    # Optional: restrict transfer fetches to one TRC-20 contract. TronGrid filters
    # server-side, which on a busy wallet is the difference between a handful of
    # USDT transfers and a thousand rows of airdropped spam tokens. Off by
    # default so a trace still sees every token unless the operator asks.
    tron_contract_filter: str | None = None
    # Opening-balance derivation is opt-in. It is expensive: on TRON the past
    # balance has to be derived from a live read plus every transfer since the
    # case block, which is a page-through per wallet, and on a wide window that
    # is minutes of enforced waiting. Nothing in the product reads the number -
    # no rule, no score, no page element - so the default is off and the
    # conservation block reports not_available instead.
    balance_lookup_enabled: bool = Field(default=False)
    # How many wallets may get a balance-at-window-start lookup in one trace.
    tron_balance_lookup_limit: int = Field(default=0, ge=0, le=500)
    tron_calls_per_second: int = Field(default=5, ge=1, le=50)
    # TronGrid rate-limits on credits per second, not on requests. 1,000 is the
    # shipped default, measured end to end on the documented TRON case: the same
    # trace took 37.5s at 300 and 16.7s at 1,000. A deployment with no key should
    # stay near 300, which is what TronGrid allows without one; with a key, set
    # it to the account's per-second limit.
    tron_credits_per_second: int = Field(default=1000, ge=1, le=100_000)
    database_url: str | None = None
    admin_key: str | None = None
    analytics_db_path: Path = Field(default=APP_DIR.parent / "data" / "analytics.sqlite3")
    ml_history_pages: int = Field(default=2, ge=0, le=10)
    ml_history_wallets: int = Field(default=25, ge=0, le=200)
    # Pages per direction when Alchemy is the provider. Its page is 1,000 rows
    # against Blockscout's 50, so the two depths are not the same number.
    #
    # Two, from the measured distribution rather than from taste: of the frozen
    # set's 58 censored wallets, 35 have under 2,000 transfers and are covered
    # by two pages, and 20 have more than 10,000, which no small budget covers.
    # Ten pages returns 40 of the 58 complete against 36 at two, and leaves the
    # same twenty biggest wallets censored, so it costs five times the worst case
    # for four wallets. The tail needs a different design, not a bigger number.
    ml_history_alchemy_pages: int = Field(default=2, ge=1, le=20)
    # A second keyed source, asked only when the public endpoint and Alchemy both
    # refuse a wallet's read. Free-tier Etherscan allows 5 calls a second and
    # 100,000 a day, which is enough for the fallback path and not enough to be
    # the primary one. A page is 100 rows, so the depth is its own number again.
    # The ABI path keeps its own ETHERSCAN_API_KEY: this key is for history, so
    # turning it on cannot change how contracts are decoded.
    # Native value movements, read when a window moved no token at all and, in a
    # mixed window, for the traced wallet only. The MAX_BLOCK_RANGE cap above
    # exists to keep eth_getLogs inside a
    # free RPC tier's quota; an explorer's account API answers a block range one
    # page at a time and does not, so the native read is held to its own bound.
    # Measured on the Euler exploiter's window: 110 blocks, thirteen transactions
    # against the root, no transfer log, 88,752 ETH out.
    native_transfers_enabled: bool = True
    # TRC-20 rows carry a timestamp, not a block, and deriving it is a few
    # blocks out when the slot grid drifts. Each block is a chain lookup, so
    # the rows that get printed are read exactly and the rest are derived.
    tron_block_lookups: int = Field(default=25, ge=0, le=400)
    tron_block_lookups_by_value: int = Field(default=10, ge=0, le=400)
    # A window that moved tokens as well as the chain's own coin hides the coin
    # leg entirely: Bybit lost 401,346 ETH beside 90,375 stETH, the token read
    # found the stETH, and 78% of the value never appeared. Reading the traced
    # wallet's own coin in that window fixes it, but it changes the payload of
    # every mixed token case, so it is off until the case fixtures are re-rendered
    # from a live build rather than edited by hand.
    # A mixed window - tokens and the chain's own coin - reads the coin too, for
    # the traced wallet. Off, the Swerve case hid a 37.748 ETH payout because the
    # token read had found something, which is the Bybit shape again: the coin leg
    # is real value and its absence from the graph is a claim the trace never made.
    # The walk reads a window in batches and leaves a cursor behind, so a case
    # too large for one trace is read across runs instead of being narrowed to
    # the part that fits. Off by default: the single-pass walk is still the
    # shipped behaviour until the two are compared on the benchmark.
    batched_walk: bool = False
    walk_batch_blocks: int = Field(default=50, ge=1, le=100_000)
    # Accounts the free-trace limiter skips, by email, from a comma-separated
    # environment variable. It exists so the people who have to measure the
    # deployed app are not blocked by the cap they are measuring, without
    # inventing a tier for them: a switch is a person who asked for beta access
    # and the count of those has to stay honest. Empty or unset means nobody is
    # exempt, and a connection is never exempt, only an account.
    trace_exempt_emails: frozenset[str] = frozenset()
    native_read_root_when_tokens: bool = True
    # Follow the value through a contract the walk refuses, by amount match only:
    # same token, amount within two percent, capped at three hops. Off by default
    # until Dhruv decides, because it changes what a graph means - an edge found
    # by amount match is an inference, not a wallet-to-wallet transfer.
    value_following_through_contracts: bool = False
    native_max_blocks: int = Field(default=2000, ge=1, le=100_000)
    # Every address in the native walk is up to two account-API calls per page, so
    # the walk is bounded tighter than the log walk: a trace that spends its whole
    # budget on API calls returns nothing either.
    native_max_addresses: int = Field(default=25, ge=1, le=1_000)
    # One hop past the root. Reading a second hop means reading the pools and
    # routers the first hop touched, and their own native activity is the whole
    # chain's business: the Euler case at depth two pulls in WETH's ETH
    # withdrawals, two hundred rows of wallets that have nothing to do with the
    # case. One hop already shows what the first hop received and paid out.
    native_max_depth: int = Field(default=1, ge=0, le=4)
    # Rows one address may contribute from one hop out. A pool or a router that
    # the first hop touched answers with every ETH withdrawal it made in the
    # window - WETH alone is about 1,500 in 110 blocks - and those wallets are
    # not the case. The cut keeps the rows that touch this case first and then
    # the largest, and the report says the list was cut and by how much.
    native_max_rows_per_address: int = Field(default=100, ge=1, le=5_000)
    native_pages_per_address: int = Field(default=2, ge=1, le=10)
    native_cache_path: Path = Field(default=APP_DIR.parent / "data" / "native_transfers.sqlite3")

    etherscan_history_api_key: str | None = None
    etherscan_history_base_url: str = Field(default="https://api.etherscan.io/v2/api")
    etherscan_history_pages: int = Field(default=2, ge=1, le=40)
    analytics_salt: str = Field(default="sentinel-demo-analytics")

    @classmethod
    def from_env(cls) -> "Settings":
        balance_lookup_enabled = os.getenv("BALANCE_LOOKUP_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
        return cls(
            ethereum_rpc_url=os.getenv("ETHEREUM_RPC_URL", "http://localhost:8545"),
            rpc_timeout_seconds=int(os.getenv("RPC_TIMEOUT_SECONDS", "20")),
            block_chunk_size=int(os.getenv("BLOCK_CHUNK_SIZE", "5000")),
            max_total_logs=int(os.getenv("MAX_TOTAL_LOGS", "20000")),
            max_trace_addresses=int(os.getenv("MAX_TRACE_ADDRESSES", "100")),
            etherscan_api_key=os.getenv("ETHERSCAN_API_KEY") or None,
            ethereum_rpc_urls=os.getenv("ETHEREUM_RPC_URLS") or None,
            etherscan_base_url=os.getenv("ETHERSCAN_BASE_URL", "https://api.etherscan.io/api"),
            etherscan_calls_per_second=int(os.getenv("ETHERSCAN_CALLS_PER_SECOND", "5")),
            cache_enabled=os.getenv("CACHE_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
            cache_ttl_seconds=int(os.getenv("CACHE_TTL_SECONDS", "900")),
            persistence_path=Path(os.getenv("PERSISTENCE_PATH", str(APP_DIR.parent / "data" / "analyzer_cache.sqlite3"))),
            public_demo=os.getenv("PUBLIC_DEMO", "false").lower() in {"1", "true", "yes", "on"},
            require_model=os.getenv("SKELF_REQUIRE_MODEL", "false").lower() in {"1", "true", "yes", "on"},
            max_block_range=int(os.getenv("MAX_BLOCK_RANGE", "400")),
            contract_root_max_blocks=int(os.getenv("CONTRACT_ROOT_MAX_BLOCKS", "400")),
            analysis_timeout_seconds=int(os.getenv("ANALYSIS_TIMEOUT_SECONDS", "120")),
            analysis_log_budget=int(os.getenv("ANALYSIS_LOG_BUDGET", "5000")),
            analysis_address_budget=int(os.getenv("ANALYSIS_ADDRESS_BUDGET", "400")),
            analysis_estimate_seconds=int(os.getenv("ANALYSIS_ESTIMATE_SECONDS", "90")),
            analysis_call_seconds=float(os.getenv("ANALYSIS_CALL_SECONDS", "0.15")),
            supabase_url=os.getenv("SUPABASE_URL", ""),
            supabase_anon_key=os.getenv("SUPABASE_ANON_KEY", ""),
            tron_api_url=os.getenv("TRON_API_URL", "https://api.trongrid.io"),
            tron_api_key=os.getenv("TRON_API_KEY") or None,
            tron_max_block_range=int(os.getenv("TRON_MAX_BLOCK_RANGE", "50000")),
            tron_page_limit=int(os.getenv("TRON_PAGE_LIMIT", "200")),
            tron_max_rows_per_address=int(os.getenv("TRON_MAX_ROWS_PER_ADDRESS", "400")),
            tron_max_pages_per_address=int(os.getenv("TRON_MAX_PAGES_PER_ADDRESS", "25")),
            tron_max_trace_addresses=int(os.getenv("TRON_MAX_TRACE_ADDRESSES", "30")),
            tron_contract_filter=os.getenv("TRON_CONTRACT_FILTER") or None,
            balance_lookup_enabled=balance_lookup_enabled,
            tron_balance_lookup_limit=(
                int(os.getenv("TRON_BALANCE_LOOKUP_LIMIT", "40")) if balance_lookup_enabled else 0
            ),
            tron_calls_per_second=int(os.getenv("TRON_CALLS_PER_SECOND", "5")),
            tron_credits_per_second=int(os.getenv("TRON_CREDITS_PER_SECOND", "1000")),
            database_url=os.getenv("DATABASE_URL") or None,
            admin_key=os.getenv("ADMIN_KEY") or None,
            analytics_db_path=Path(os.getenv("ANALYTICS_DB_PATH", str(APP_DIR.parent / "data" / "analytics.sqlite3"))),
            ml_history_pages=int(os.getenv("ML_HISTORY_PAGES", "2")),
            ml_history_wallets=int(os.getenv("ML_HISTORY_WALLETS", "25")),
            ml_history_alchemy_pages=int(os.getenv("ML_HISTORY_ALCHEMY_PAGES", "2")),
            native_transfers_enabled=os.getenv("NATIVE_TRANSFERS_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
            native_read_root_when_tokens=os.getenv("NATIVE_READ_ROOT_WHEN_TOKENS", "true").lower() in {"1", "true", "yes", "on"},
            batched_walk=os.getenv("BATCHED_WALK", "false").lower() in {"1", "true", "yes", "on"},
            trace_exempt_emails=frozenset(
                email.strip().lower()
                for email in (os.getenv("TRACE_EXEMPT_EMAILS") or "").split(",")
                if email.strip()
            ),
            walk_batch_blocks=int(os.getenv("WALK_BATCH_BLOCKS", "50")),
            value_following_through_contracts=os.getenv("VALUE_FOLLOWING_THROUGH_CONTRACTS", "false").lower() in {"1", "true", "yes", "on"},
            native_max_blocks=int(os.getenv("NATIVE_MAX_BLOCKS", "2000")),
            native_max_addresses=int(os.getenv("NATIVE_MAX_ADDRESSES", "25")),
            native_max_depth=int(os.getenv("NATIVE_MAX_DEPTH", "1")),
            native_max_rows_per_address=int(os.getenv("NATIVE_MAX_ROWS_PER_ADDRESS", "100")),
            native_pages_per_address=int(os.getenv("NATIVE_PAGES_PER_ADDRESS", "2")),
            native_cache_path=Path(os.getenv("NATIVE_CACHE_PATH", str(APP_DIR.parent / "data" / "native_transfers.sqlite3"))),
            etherscan_history_api_key=os.getenv("ETHERSCAN_HISTORY_API_KEY") or None,
            etherscan_history_base_url=os.getenv("ETHERSCAN_HISTORY_BASE_URL", "https://api.etherscan.io/v2/api"),
            etherscan_history_pages=int(os.getenv("ETHERSCAN_HISTORY_PAGES", "2")),
            analytics_salt=os.getenv("ANALYTICS_SALT", "sentinel-demo-analytics"),
        )
