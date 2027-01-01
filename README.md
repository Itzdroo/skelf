# Skelf

Skelf traces stolen crypto and tells an investigator where it went.

> The project was called Sentinel until 16 Dec 2026 and Cupel until 20 Dec 2026. The repository was renamed each time (GitHub redirects the old links), and the demo moved from `sentinel-avfp.onrender.com` to `cupel.onrender.com` and now to `skelf.onrender.com`.

Give it an address and a block range. It pulls every token and NFT transfer in that window, and the traced wallet's own ETH movements as well - read from normal and internal transactions, marked native rather than passed off as token transfers, and read whether or not the window also moved tokens - draws the money flow, runs rule checks, ranks the wallets downstream of the theft, and writes a report that a cyber-crime cell, a lawyer or a compliance team can hand to someone else.

Ethereum and TRON are both traced today. TRON support exists because the Indian cases we expect to see settle as USDT on TRC-20, and that is an assumption from the market rather than something we have measured on our own data. A TRON case gets the same graph, the same exit hop and the same rule checks as Ethereum. The risk ranking is Ethereum-only: the model was fitted on Ethereum behaviour and does not transfer to TRON, so TRON cases are traced and checked but not ranked.

Live demo: <https://skelf.onrender.com/> (free tier, it sleeps when idle, first load takes about a minute)

Marketing site: <https://skelf.vercel.app/>. Its source is `site/` in this repository, deployed to Vercel as a static site by API rather than through the Vercel GitHub app, so Vercel is not wired to this repository on purpose: the app asks for write access to the code, workflows and hooks, and the site does not need it. Changing anything under `site/` does not deploy by itself - the files have to be pushed to the Vercel project as a new deployment.

## What it is, in one paragraph

Skelf is a tracing tool for the investigators who cannot buy an enterprise platform: a state or district cyber-crime cell taking a crypto complaint with no tooling, a private investigator or detective agency working a fraud, a lawyer or insolvency practitioner tracing funds for a client. Give it one wallet and one block range and it pulls the transfers, draws the flow, runs named rule checks, ranks the wallets downstream of the first hop out, and writes a report you can hand to someone else. Shipped and working today: Ethereum (ERC-20, ERC-721, and native ETH, including the traced wallet's own coin in a mixed window), TRON (TRC-20), the rule checks, the explainable logistic ranking, JSON and PDF export, and a free token-identity check. Not shipped: team case management, an API with an uptime commitment, other EVM chains beyond a smoke test, and TRC-721 on TRON. How each part decides, and what it does not do, is written up at `/methods` on the demo (`app/static/methods.html`).

## Who it is not for

Skelf is not an enterprise blockchain-intelligence platform, and it is not a replacement for one. Chainalysis, TRM, Elliptic and Breadcrumbs sell to exchanges, banks and large firms, on annual contracts at enterprise prices, with attribution to named entities, cross-chain clustering and a support team behind them. If you need that, buy one of those. Skelf is for the single complaint, the small case, the investigator with a wallet address and no budget for a seat licence, and it stops at the first question such a case turns on: where did the money go, and which wallet do I read first.

## What it does

- **Trace.** Ingests historical ERC-20 and ERC-721 transfer logs from an EVM RPC provider, or TRC-20 transfers from TRON's HTTP API, decodes them with ABI-aware fallback, and builds a wallet-to-wallet flow graph.
- **Draw.** Renders the flow as an interactive Sankey or node-link graph, opening on the wallet you entered and its neighbours.
- **Check.** Rule checks flag peeling chains, splitter and mixer behaviour, fan-out, liquidity drains, flash loans, burn addresses and exchange touchpoints.
- **Rank.** A logistic model scores the wallets downstream of the exit hop, with the features that drove each score listed next to it.
- **Report.** Export the case as JSON or a print-ready PDF: plain-language summary, transfer timeline, suspected wallets, and a draft freeze / KYC-preservation request per exchange touchpoint.

The **exit hop** is the first transfer out of the traced wallet that does not land on a known exchange, a token contract, a protocol contract or a burn address. Everything after it is where the money is going, which is the part an investigator actually needs.

## Who it is for

Small and mid-size investigators. A state cyber-crime cell taking a crypto complaint with no tooling. A lawyer or insolvency practitioner tracing funds for a client. A compliance desk at a small exchange. They cannot buy Chainalysis, TRM or Elliptic, and most of them cannot read a raw block explorer. Skelf turns a block range into something they can act on, in plain language.

## What is free, what will be paid

The line: **free trace, explained risk, and the last mile.** The trace and the reasoning behind it stay open. What gets charged for later is running it at volume for a team, and the parts that need curated data or someone accountable behind the service.

**Free now**

| | |
| --- | --- |
| The trace engine | log ingestion, decoding, graph building, caching |
| The graph UI | Sankey and node-link views, focus, JSON and PDF export |
| The rule checks | the heuristics above, with thresholds you can tune per case |
| The risk model, as it stands | v0.2.0, provisional, described below |
| The demo | the hosted instance, free to use in a browser |
| The source | read it, run it locally, modify it (see [Licence](#licence)) |

**Paid later**

| | |
| --- | --- |
| Hosted runs at volume | larger block ranges, queued runs, no shared-demo limits |
| The label corpus | curated scam and benign labels, case outcomes, refreshed |
| The action layer | freeze requests, filings and exchange escalation with tracked follow-up |
| Team case management | shared cases, roles and an audit trail across an investigation team |
| API with an SLA | programmatic access with uptime and support commitments |

The tiers are published on the landing page as an offer you reply to: there is no checkout, nothing on them is metered or gated in the demo, and a paid case is run by hand. The features in the table above are not built beyond what the demo does. There are no users, no pilots and no invoices.

## Where it actually is

Written plainly, because the demo is public and people will check:

- **Ethereum works.** The other EVM chains (Polygon, BNB Smart Chain, Arbitrum, Base) are wired through the same registry but have not been run against live RPC beyond a smoke test. Treat them as untested.
- **TRON works, TRC-20 only.** USDT and other TRC-20 tokens are traced from a wallet address. TRC-721 (NFT) transfers are not read, and a token contract as the trace root returns nothing: on TRON the trace starts from a wallet. See [TRON](#tron).
- **The public deployment caps block ranges at 5 blocks** (`MAX_BLOCK_RANGE`; the code default is 400, the deployment sets 5). Wider ranges need a paid RPC plan; the cap is there so a demo request cannot burn a month of quota. Raise it deliberately. The native read is not a log query and is not held to that cap: it is bounded by `NATIVE_MAX_BLOCKS` (2,000) and by `NATIVE_MAX_DEPTH` (one hop past the traced wallet).
- **Native ETH is read, not inferred.** A window with no token transfer at all is re-read for the chain's own coin: normal and internal transactions from the public explorer, Alchemy, then Etherscan, cached per address and window. Every row is marked `NATIVE` and prints as `ETH (native)`, so a reader can tell it from a token transfer. Mixed windows read the traced wallet's own coin as well, one address and no expansion, because a window that moved both used to hide the coin leg entirely: Bybit's ETH was 78% of its loss and never appeared. That read covers the traced wallet only, so on such a case the coin legs of the other wallets are not read and a value total is a floor rather than a whole. `NATIVE_READ_ROOT_WHEN_TOKENS` turns it off.
- **The demo is demo-grade.** Render free tier sleeps after idle, saved cases and watchlists are locked on the public instance, and anything stored may be wiped.
- **The risk model is provisional** and the app says so wherever a score appears. See the next section.
- **The exchange registry is partial.** `app/data/exchanges.json` ships 41 Ethereum and 39 TRON wallets
  that explorers tag as belonging to an exchange, each with its tag and the URL it was read from. A wallet
  that is not in the file is unknown, not cleared: it can be an exchange the file does not cover.
- **No case has ever been used for training.** There are no solved cases yet.
- **The rule findings are the evidence.** The model only tells an investigator which wallet to read first.

## TRON

TRON is a first-class chain here, not a bolt-on. A trace takes a TRON wallet, a block range and returns the same graph, rule findings and exit hop as an Ethereum case. It does not return a risk ranking: see the last bullet below.

- **What is traced.** TRC-20 token transfers involving the address, in both directions, decoded with the same decoder as the EVM path. USDT is the case this was built for, on the assumption that the Indian cases we expect settle as USDT on TRON. That assumption comes from the market, not from our own data.
- **Addresses stay in their own form.** TRON addresses are base58 (`T...`). They are compared case-insensitively and always displayed exactly as the chain writes them.
- **Block ranges are wider.** TRON blocks are 3 seconds, so the same wall-clock window is about 4x the block count. `TRON_MAX_BLOCK_RANGE` defaults to 50,000 blocks (about 42 hours) instead of the 5-block EVM cap, because a TRON query is address-scoped and costs the same whatever the range.
- **The "Window" is a duration, not a block count.** The rule is "did this happen quickly", so the input is seconds: the default 24s is 2 blocks on Ethereum and 8 on TRON. Before this, the same 2-block window asked for 24s on Ethereum and 6s on TRON, and TRON carried a separate 20-block default to compensate. One conversion in `app/core/chains.py` turns the duration into the chain's blocks for every rule and every feature, capped at 60 blocks; when the cap binds, the payload says so.
- **What differs under the hood.** TRON has no `eth_getLogs`; the trace uses the address-scoped TRC-20 transfer endpoint, which returns no block number and no log index. Block numbers are derived from TRON's fixed 3-second slot grid and checked against `getblockbynum`; the log index is derived from the transfer itself so de-duplication still works. The adapter produces the same log shape the rest of the pipeline already consumes, which is why the graph builder, the rule engine, the feature builder and the risk model are not forked.
- **The model is the same model, but it is not used for ranking on TRON.** One feature schema (`cupel.ml.v2`), the same weights, the same per-wallet drivers. Those weights were fitted on Ethereum wallet behaviour and they do not transfer: scored on unchanged rows the model ranks sanctioned TRON wallets below ordinary ones, and at equal activity it still inverts. So a TRON case produces no ranking at all, and the note where the ranking would be says why. The rules, the graph and the exit hop are the evidence on TRON.

To try it, run locally with no extra configuration (the public TRON API is the default endpoint) and enter:

- Address: `TVvKwC3N8WVenMRjg7Wnx72rVaxsAkFXCe`
- Chain: TRON
- From block `88668674`, to block `88699874` (about 26 hours of a dispersal)

That address was named in a public Chainabuse report of an advance-fee fraud; the window covers the incoming payment and the split that followed. A `TRON_API_KEY` from TronGrid raises the rate limit; without one the public endpoint suspends for a few seconds when the free credit budget is exceeded, which makes wide traces slower.

**The documented case.** The TRON sample case file is the Kyrrex theft of 1 July 2024. The hot wallet `TVjwYFzwVxL7VWhpHJYNBsF8Pv79eDsoqF` paid 7,925,454.140749 USDT to `TLAD2m71VqtEEz7uH7gwTSRqknK83JgdV6` - the $7.9m USDT on TRON the published record reports, to the wallet it names as the attacker - in block 63,061,550, and the whole balance left that wallet again for SunSwap's SmartExchangeRouter in three swaps inside the same five minutes. It runs from the demo in one click, the payload behind its case file is `app/data/sample_case_tron.json`, and the file itself is `app/static/skelf-sample-case-file-tron.pdf`. What it proves is that the trace reaches the published attacker from the wallet that paid it, with the amount the chain records and conservation reading the same amount in and out. It does not rank anything: TRON cases are not ranked, and the case says so where the ranking would be.

## The risk model is provisional

The shipped model (version 0.2.0, trained 2026-12-15) is a logistic model over wallet behaviour. It ships as the private `skelf_ml` package, installed at build time; the public tree has no ranking code and the app refuses to start without it. It is a ranking signal, not a probability, and the app prints that line next to every ranked list.

- Trained on 147 wallets from the public ScamSniffer scam and phishing blacklist against 135 ordinary wallets whose activity spread was matched to theirs, rebuilt from public Blockscout transfer history.
- Held-out ROC AUC 0.872, PR AUC 0.904, on 84 held-out Ethereum wallets; both are upper bounds, because the busiest wallets were dropped when their history ran past the fetch page cap and the ones dropped were mostly ordinary. Full metrics and the limits are in the model card inside the private package.
- It has been tested against two sources it never saw (Etherscan hack-alert tags, the OFAC sanctions list, both Ethereum address lists) and puts those wallets in its high band about eleven and nine times as often as ordinary wallets, though less often than its own scam class: evidence that the behaviour carries to Ethereum wallets it has not seen, rather than confirmation.
- It will flag a legitimate wallet that moves value straight through, such as a trader or a bridge user, as suspicious. The sample is small and the negative class is assumed benign, not verified.
- The caveat text ships inside the model artifact, so the API note and the on-screen note always belong to the model that is actually loaded.

## Run it locally

Python 3.10 or newer, and an RPC URL with `eth_getLogs` (an Alchemy, Infura or QuickNode endpoint).

**The ranking model is not in this repository.** It ships as a private package, `skelf-ml`. Without
it the app runs unranked: it traces the case, draws the graph, finds the exit hop and writes the
report, and the page says in the ranking panel that no wallet is scored and why. Nothing is hidden
and nothing is invented - there is simply no model in the checkout.

```bash
git clone https://github.com/Itzdroo/skelf.git && cd skelf
pip install -r requirements.txt
export ETHEREUM_RPC_URL="https://eth-mainnet.g.alchemy.com/v2/YOUR_KEY"
python -m uvicorn app.main:app --reload     # runs unranked, and says so on the page
```

To get a ranking, install the private package first; it needs a read-only token for
`Itzdroo/skelf-ml`:

```bash
pip install "skelf-ml @ git+https://<token>@github.com/Itzdroo/skelf-ml.git"
```

The deployed service at <https://skelf.onrender.com> runs with the package installed and sets
`SKELF_REQUIRE_MODEL=1`, so a build there that loses the package refuses to start instead of serving
cases with no ranking.

```bash
git clone https://github.com/Itzdroo/skelf.git
cd skelf
git checkout main                # the trunk the demo deploys from
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

export ETHEREUM_RPC_URL="https://eth-mainnet.g.alchemy.com/v2/YOUR_KEY"
python -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. The API docs are at `/docs` unless you set `PUBLIC_DEMO=true`, which turns them off along with cases, watchlists and complaint reports.

With Docker:

```bash
export ETHEREUM_RPC_URL="https://eth-mainnet.g.alchemy.com/v2/YOUR_KEY"
printf '%s' "<read-only token for Itzdroo/skelf-ml>" > ~/.skelf-ml-token
export SKELF_ML_TOKEN_FILE=~/.skelf-ml-token
docker compose up --build
```

The image installs the private package from a pinned commit, with the token passed as a build
secret rather than a build argument, so it never lands in the image. The build stops if the secret
is missing.

Settings are environment variables, read at startup. `.env.example` lists every one of them with a
note on what it is for; copy it to `.env` and fill in what you have:

| Variable | Default | What it does |
| --- | --- | --- |
| `ETHEREUM_RPC_URL` | `http://localhost:8545` | RPC endpoint for Ethereum |
| `ANKR_ETHEREUM_RPC_URL` | unset | Backup Ethereum endpoint from a second company (Ankr), asked only when the primary refuses a call; unset means one provider, as before |
| `POLYGON_RPC_URL`, `BSC_RPC_URL`, `ARBITRUM_RPC_URL`, `BASE_RPC_URL` | unset | Additional chains; unset means the chain is disabled |
| `MAX_BLOCK_RANGE` | `5` | Hard cap on blocks per request (EVM chains) |
| `TRON_API_URL` | `https://api.trongrid.io` | TRON HTTP API base URL |
| `TRON_API_KEY` | unset | TronGrid API key; raises the rate limit |
| `TRON_MAX_BLOCK_RANGE` | `50000` | Hard cap on blocks per TRON request |
| `TRON_MAX_TRACE_ADDRESSES` | `30` | Addresses followed per TRON trace |
| `TRON_MAX_ROWS_PER_ADDRESS` | `400` | TRC-20 transfers read per address before the trace says it truncated |
| `TRON_CALLS_PER_SECOND` | `5` | Client-side ceiling on TRON API calls |
| `ML_HISTORY_PAGES` | `2` | Pages of each ranked wallet's history fetched for scoring; `0` disables widening |
| `ML_HISTORY_WALLETS` | `25` | Most wallets widened per case, chosen by their case-window score; `0` disables widening |
| `BLOCK_CHUNK_SIZE` | `5000` | Log query size; large ranges split and retry automatically |
| `MAX_TOTAL_LOGS` | `20000` | Ceiling on decoded logs per request |
| `CACHE_ENABLED`, `CACHE_TTL_SECONDS` | `true`, `900` | SQLite result cache |
| `PERSISTENCE_PATH` | `data/analyzer_cache.sqlite3` | Where the cache lives |
| `ETHERSCAN_API_KEY` | unset | Better ABI decoding when set |
| `PUBLIC_DEMO` | `false` | Locks case, watchlist and complaint endpoints, hides `/docs` |
| `DATABASE_URL` | unset | Postgres for the optional usage analytics |

### Data providers

History for the risk model comes from three providers, asked in this order:

1. **Blockscout** (`eth.blockscout.com`), the primary, and keyless. Every published figure was measured
   on its rows.
2. **Alchemy**, asked only when Blockscout refuses a wallet's read. It is used when `ETHEREUM_RPC_URL`
   names an Alchemy host, and `ML_HISTORY_ALCHEMY_PAGES` sets its depth.
3. **Etherscan**, asked when both of those refuse and `ETHERSCAN_HISTORY_API_KEY` is set. A free key
   allows 5 calls a second, which is enough for this path and not enough to be the primary one.

Both fallbacks are Ethereum-only today. A wallet that every configured source refuses is kept as a
refusal, not as an empty history, so the case says the wallet was not read instead of scoring it as a
quiet one. Each row records which provider answered, and a row read from a fallback is marked as one.

Tracing is separate from history. Ethereum needs `ETHEREUM_RPC_URL`, with `ANKR_ETHEREUM_RPC_URL` as a
backup asked only when the primary refuses a call. TRON needs no key at all. `ETHERSCAN_API_KEY` is for
decoding contract ABIs, not for history; `ETHERSCAN_HISTORY_API_KEY` is the other way round.

What degrades without each key:

- No `ETHEREUM_RPC_URL`: Ethereum cannot be traced at all, since the default is a local node.
- No Alchemy host and no `ETHERSCAN_HISTORY_API_KEY`: a wallet Blockscout refuses stays unread, and the
  case reports it as unread.
- No `ANKR_ETHEREUM_RPC_URL`: one tracing provider, so a refusal from it ends that trace with an error
  rather than being retried elsewhere.
- No `ETHERSCAN_API_KEY`: contract calls show selectors rather than function names.
- No `TRON_API_KEY`: TronGrid's keyless credit ceiling applies, so TRON cases run slower and can be
  throttled.
- No `POLYGON_RPC_URL`, `BSC_RPC_URL`, `ARBITRUM_RPC_URL` or `BASE_RPC_URL`: those chains are disabled.

Run the tests:

```bash
pip install -r requirements-dev.txt
pytest
```

A first request that produces everything, including the risk panel:

- Address: `0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea`
- From block `16905890`, to block `16905894`
- Mode: Automated Exploit Reconstruction

A first request on TRON, which needs no RPC key at all:

- Chain: TRON
- Address: `TVvKwC3N8WVenMRjg7Wnx72rVaxsAkFXCe`
- From block `88668674`, to block `88699874`
- Mode: Automated Exploit Reconstruction

## Run it on the demo

<https://skelf.onrender.com/> runs `main`, deployed by Render on every push to it.

- Free tier: the instance sleeps when nobody is using it. The first load can take a minute, and a request may time out while it wakes.
- The demo banner on the page is not decoration: the instance is shared, analyses are not private, and stored data can be wiped.
- Cases, watchlists and complaint reports are switched off there. Run it locally to use those.
- Block ranges are capped at 5 blocks on the EVM chains by the deployment's `MAX_BLOCK_RANGE`, not by the code: the same build run locally reads 400, so pick a window where something happened.
  TRON keeps its own default of 50,000 blocks, which is a bit under two days at three seconds a block.

## API

| Endpoint | What it does |
| --- | --- |
| `POST /api/analyze` | Run a trace and return the graph, findings and risk assessment |
| `GET /api/chains` | Which chains are configured, with address hint and default window |
| `POST /api/cases`, `GET /api/cases` | Save and reload analyses (local installs) |
| `POST /api/complaint-report` | Police-ready package with freeze request drafts (local installs) |
| `POST /api/watchlist`, `POST /api/watchlist/check` | Follow a wallet, record movements since the last check (local installs) |
| `GET /api/health` | Liveness |

## Licence

Open source under the **GNU Affero General Public License 3.0** (see [`LICENSE`](LICENSE) for the full text, and [`LICENSE-SUMMARY.md`](LICENSE-SUMMARY.md) for the short version).

You can read the code, run it, change it and share it, including commercially. If you run a modified version as a network service, you have to offer its users the corresponding source.

Skelf was source-available under the Business Source License 1.1 until 1 January 2027. It is open source now, and versions released from that date are AGPL-3.0.

## Status

Built by Dhruv Rajagopalan. Skelf is co-founded with Lakshya Budhauliya. Not a registered company yet, no users yet. If you are an investigator who wants to try it on a real case, or you have a solved case you would let it learn from, that is the most useful thing you could send.
