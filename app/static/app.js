const state = {
  payload: null,
  mode: "node-link",
  focusDepth: 2,
  expanded: new Set(),
  pinned: new Set(),
  selected: null,
  graph: null,
  positions: null,
  transform: null,
  legendDismissed: false,
  sankeySummary: null,
  candidateListExpanded: false,
  candidatesCombined: 0,
  selectedCandidate: null,
  svg: null,
  zoom: null,
  simulation: null,
};

const form = document.querySelector("#analyze-form");

// The documented cases, so the first screen has something to press. Each is the
// same target and window its own sample case file is written from: an Ethereum
// wallet over five blocks, and the Kyrrex TRON hot wallet over the theft and the
// dispersal that followed it, whose attacker wallet is published.
const DOCUMENTED_CASES = {
  ethereum: {
    target: "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea",
    from_block: 16905890,
    to_block: 16905894,
    profile: "incident_response",
    chain: "ethereum",
  },
  tron: {
    target: "TVjwYFzwVxL7VWhpHJYNBsF8Pv79eDsoqF",
    from_block: 63061500,
    to_block: 63061700,
    profile: "incident_response",
    chain: "tron",
  },
};
const DOCUMENTED_CASE = DOCUMENTED_CASES.ethereum;

function runDocumentedCase() {
  runDocumentedCaseNamed("ethereum");
}

function runDocumentedTronCase() {
  runDocumentedCaseNamed("tron");
}

function runDocumentedCaseNamed(name) {
  const documented = DOCUMENTED_CASES[name];
  if (!documented) return;
  const target = document.querySelector("#target");
  const from = document.querySelector("#from-block");
  const to = document.querySelector("#to-block");
  const profile = document.querySelector("#analysis-profile");
  if (!target || !from || !to) return;
  // The chain is set first. Switching it clears the block range, because a block
  // number belongs to one chain, so a range assigned before the switch is wiped
  // by it and the TRON case would run on an empty window.
  if (chainSelect && documented.chain && chainSelect.value !== documented.chain) {
    chainSelect.value = documented.chain;
    applyChainHints(documented.chain);
  }
  target.value = documented.target;
  // Assigning value from code fires no input event, so the line under the field
  // that shows both ends of a long address would stay empty on the documented
  // case, which is the one path a first-time buyer takes.
  target.dispatchEvent(new Event("input", { bubbles: true }));
  syncTargetEnds();
  from.value = String(documented.from_block);
  to.value = String(documented.to_block);
  if (profile) profile.value = documented.profile;
  if (profileChosenInput) profileChosenInput.value = "false";
  form.requestSubmit();
}
// The address field shows about thirty of forty-two characters, so the end of a
// pasted address is out of sight on the one field where a wrong value means a
// wrong case. Both ends are repeated under the field. Wired at load rather than
// inside the chain hints, because the documented-case button sets the value from
// code and that is the first path a buyer takes.
function syncTargetEnds() {
  const input = document.querySelector("#target");
  const line = document.querySelector("#target-full");
  if (!input || !line) return;
  const value = String(input.value || "").trim();
  if (value.length <= 24) {
    line.hidden = true;
    line.textContent = "";
    return;
  }
  line.hidden = false;
  line.textContent = `${value.slice(0, 10)}...${value.slice(-8)} (${value.length} characters)`;
}
{
  const input = document.querySelector("#target");
  if (input) {
    input.addEventListener("input", syncTargetEnds);
    input.addEventListener("change", syncTargetEnds);
    syncTargetEnds();
  }
}

const statusPill = document.querySelector("#status-pill");
const submitButton = document.querySelector("#submit-button");
const chart = document.querySelector("#chart");
const chartFrame = document.querySelector(".chart-frame");
const workspacePanel = document.querySelector(".workspace");
const statsGrid = document.querySelector("#stats-grid");
const anomalyList = document.querySelector("#anomaly-list");
const warningList = document.querySelector("#warning-list");
const resetZoomButton = document.querySelector("#reset-zoom");
const modeButtons = Array.from(document.querySelectorAll("[data-mode]"));
const featureCards = Array.from(document.querySelectorAll("[data-profile]"));
const analysisProfileInput = document.querySelector("#analysis-profile");
const profileChosenInput = document.querySelector("#profile-chosen");
const reportPanel = document.querySelector("#report-panel");
const exportReportButton = document.querySelector("#export-report");
const exportFormat = document.querySelector("#export-format");
const graphBanner = document.querySelector("#graph-banner");
const graphPopup = document.querySelector("#graph-popup");
const cacheInput = document.querySelector("#use-cache");
const chainSelect = document.querySelector("#chain");
const updatesForm = document.querySelector("#updates-form");
const updatesStatus = document.querySelector("#updates-status");

const chainMeta = new Map();

/**
 * The exchange wallets the server knows, by lowercased address.
 *
 * A trace can say a wallet behaves like an exchange; only the registry can say
 * which exchange published that address, and a freeze request has to name the
 * compliance team it goes to. So the letter is addressed from this list, not
 * from the role tag alone.
 */
const exchangeRegistry = { loaded: false, asOf: null, byAddress: new Map() };

async function loadChains() {
  try {
    const response = await fetch("/api/chains", { headers: { Accept: "application/json" } });
    if (!response.ok) {
      return;
    }
    const data = await response.json();
    const chains = Array.isArray(data.chains) ? data.chains : [];
    const configured = chains.filter((chain) => chain.configured);
    if (!configured.length || !chainSelect) {
      return;
    }
    chainSelect.innerHTML = "";
    for (const chain of configured) {
      const option = document.createElement("option");
      option.value = chain.key;
      option.textContent = chain.display_name;
      chainSelect.appendChild(option);
      chainMeta.set(chain.key, chain);
    }
    applyChainHints(chainSelect.value);
    chainSelect.addEventListener("change", () => applyChainHints(chainSelect.value));
    const windowField = document.querySelector("#window");
    if (windowField) {
      windowField.addEventListener("input", () => renderWindowNote(chainMeta.get(chainSelect.value), windowField.value));
    }
  } catch (error) {
    // Keep the default Ethereum option when the chain list cannot be loaded.
  }
}

async function loadExchanges() {
  try {
    const response = await fetch("/api/exchanges", { headers: { Accept: "application/json" } });
    if (!response.ok) {
      return;
    }
    const data = await response.json();
    exchangeRegistry.asOf = data.as_of || null;
    for (const entry of data.exchanges || []) {
      if (!entry || !entry.address) {
        continue;
      }
      exchangeRegistry.byAddress.set(String(entry.address).toLowerCase(), entry);
    }
    exchangeRegistry.loaded = true;
    // A trace may already be on screen when the list lands: the report panel
    // says how many exchanges it reached, which needs the list.
    if (state.payload) {
      renderReport(state.payload);
    }
  } catch (error) {
    // Without the list the letter cannot name an exchange, and the panel stays
    // quiet rather than claiming the trace touched none.
  }
}

/**
 * An address does not look the same on every chain, and neither does a block:
 * two blocks is about 24s on Ethereum and about 6s on TRON. Both hints come
 * from the chain registry so the form matches the chain that is selected.
 */
let hintedChain = null;

function applyChainHints(key) {
  const chain = chainMeta.get(key);
  if (!chain) {
    return;
  }
  // A block number belongs to one chain. Switching from Ethereum to TRON used to
  // carry 16905890 across, which is not a TRON block at all: the trace then reads
  // a window that does not exist on the chain the user just picked. Clearing the
  // range leaves the form saying "latest", which is the honest default.
  const chainChanged = hintedChain !== null && hintedChain !== key;
  hintedChain = key;
  if (chainChanged) {
    const fromBlock = document.querySelector("#from-block");
    const toBlock = document.querySelector("#to-block");
    if (fromBlock) fromBlock.value = "";
    if (toBlock) toBlock.value = "latest";
  }
  const targetInput = document.querySelector("#target");
  if (targetInput) {
    targetInput.placeholder = chain.address_hint || "0x...";
    targetInput.minLength = chain.family === "tron" ? 34 : 42;
  }
  const windowInput = document.querySelector("#window");
  // The window is a duration, so switching chain must not carry a block count
  // across: two Ethereum blocks is 24 seconds, which is eight TRON blocks.
  if (windowInput && chain.default_window_seconds != null) {
    windowInput.value = String(chain.default_window_seconds);
  }
  renderWindowNote(chain, windowInput ? windowInput.value : null);
}

/**
 * Say on the form when the chain cannot cover the window that was asked for.
 *
 * The detectors compare block numbers, so a duration becomes a block count, and
 * a fast chain hits the cap: 24s is 2 blocks on Ethereum and 96 slots on
 * Arbitrum, where the search stops at 60. A silently narrower window would mean
 * the findings describe less time than the form says, so the form says it. The
 * payload carries the same warning for anything reading the API.
 */
function renderWindowNote(chain, rawSeconds) {
  const note = document.querySelector("#window-note");
  if (!note || !chain) {
    return;
  }
  const seconds = Number(rawSeconds);
  const blockSeconds = Number(chain.block_seconds) || 12;
  const cap = Number(chain.max_window_blocks) || 0;
  const blocks = seconds > 0 ? Math.round(seconds / blockSeconds) : 0;
  if (!cap || blocks <= cap) {
    note.hidden = true;
    note.textContent = "";
    return;
  }
  const covered = Math.round(cap * blockSeconds * 10) / 10;
  note.hidden = false;
  note.textContent =
    `${formatSeconds(seconds)} is ${blocks} blocks on ${chain.display_name || chain.key}; ` +
    `the search stops at ${cap} blocks, so the findings cover ${formatSeconds(covered)}.`;
}

function formatSeconds(value) {
  return Number.isInteger(value) ? `${value}s` : `${value.toFixed(1)}s`;
}

loadChains();
loadExchanges();

const cancelButton = document.querySelector("#cancel-button");

let activeRequest = null;

window.addEventListener("DOMContentLoaded", () => {
  if (window.lucide) {
    window.lucide.createIcons();
  }
  revealDemoBanner();
});

async function revealDemoBanner() {
  try {
    const response = await fetch("/api/demo-status", { headers: { Accept: "application/json" } });
    if (!response.ok) return;
    const status = await response.json();
    if (status.public_demo) {
      const banner = document.getElementById("demo-banner");
      if (banner) banner.hidden = false;
      const updatesCard = document.getElementById("updates-card");
      if (updatesCard) updatesCard.hidden = false;
    }
  } catch {
    // Demo banner is informational only; ignore failures.
  }
}

const documentedCaseButton = document.querySelector("#run-documented-case");
if (documentedCaseButton) documentedCaseButton.addEventListener("click", runDocumentedCase);
const documentedTronCaseButton = document.querySelector("#run-documented-tron-case");
if (documentedTronCaseButton) documentedTronCaseButton.addEventListener("click", runDocumentedTronCase);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  await fetchAnalysis();
});

resetZoomButton.addEventListener("click", () => {
  if (state.svg && state.zoom) {
    state.svg.transition().duration(200).call(state.zoom.transform, d3.zoomIdentity);
  }
});

modeButtons.forEach((button) => {
  button.addEventListener("click", () => {
    state.mode = button.dataset.mode;
    modeButtons.forEach((item) => item.classList.toggle("active", item === button));
    if (state.payload) {
      renderChart(state.payload, { animate: true });
    }
  });
});

featureCards.forEach((button) => {
  button.addEventListener("click", () => {
    analysisProfileInput.value = button.dataset.profile;
    // Picking a card is what makes the run that profile. Until then the run is
    // a wallet trace, and the report says so instead of naming a profile the
    // reader never chose.
    if (profileChosenInput) profileChosenInput.value = "true";
    featureCards.forEach((item) => item.classList.toggle("active", item === button));
  });
});

if (updatesForm) {
  updatesForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const emailInput = document.querySelector("#updates-email");
    const button = document.querySelector("#updates-submit");
    updatesStatus.hidden = true;
    button.disabled = true;
    try {
      const response = await fetch("/api/signup", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ email: emailInput.value.trim(), consent: true }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const message =
          data && data.detail && data.detail.message ? data.detail.message : "Something went wrong. Try again.";
        throw new Error(message);
      }
      updatesStatus.textContent = data.already_registered
        ? "You're already on the list."
        : "You're on the list.";
      updatesStatus.classList.remove("error");
      updatesStatus.hidden = false;
      emailInput.value = "";
    } catch (error) {
      updatesStatus.textContent = error.message;
      updatesStatus.classList.add("error");
      updatesStatus.hidden = false;
    } finally {
      button.disabled = false;
    }
  });
}

exportReportButton.addEventListener("click", () => {
  if (!state.payload?.report) {
    return;
  }
  // The document leaves the building and a client reads it. Before it is built,
  // the payload is asked whether every fact the document would state is actually
  // in it. A document that contradicts its own payload is worse than no document.
  const contradictions = window.skelfCopy ? window.skelfCopy.exportContradictions(state.payload) : [];
  if (contradictions.length) {
    setFormMessage(
      `This case cannot be exported yet, because the document would contradict the data behind it: ${contradictions.join("; ")}.`,
    );
    return;
  }
  if (exportFormat.value === "freeze") {
    exportFreezeRequest(state.payload);
    return;
  }
  if (exportFormat.value === "pdf") {
    exportPdf(state.payload);
    return;
  }
  downloadJson(buildExportPackage(state.payload), reportFileName(state.payload));
});

cancelButton.addEventListener("click", () => {
  if (activeRequest) {
    activeRequest.abort();
  }
});

window.addEventListener("resize", debounce(() => {
  if (state.payload) {
    renderChart(state.payload, { animate: false });
  }
}, 180));

/**
 * The sentence to show for a failed response.
 *
 * `detail` is a string on some endpoints, `{message, details}` on ours, and an
 * array of `{loc, msg}` objects on a FastAPI validation error, which used to
 * reach the reader as "[object Object]".
 */
function errorMessageFromPayload(data) {
  const detail = data && typeof data === "object" && "detail" in data ? data.detail : data;
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail)) {
    const first = detail[0];
    if (typeof first === "string" && first.trim()) {
      return first;
    }
    if (first && typeof first === "object") {
      const text = first.msg || first.message;
      if (typeof text === "string" && text.trim()) {
        const where = Array.isArray(first.loc)
          ? first.loc.filter((part) => part !== "body" && part !== "query").join(".")
          : "";
        return where ? `${where}: ${text}` : text;
      }
    }
    return "Analysis failed";
  }
  if (detail && typeof detail === "object" && typeof detail.message === "string" && detail.message.trim()) {
    return detail.message;
  }
  return "Analysis failed";
}

async function fetchAnalysis() {
  if (activeRequest) {
    activeRequest.abort();
  }
  activeRequest = new AbortController();

  const formData = new FormData(form);
  const params = new URLSearchParams();
  for (const [key, value] of formData.entries()) {
    const trimmed = String(value).trim();
    if (trimmed === "") {
      continue;
    }
    params.set(key, trimmed);
  }
  params.set("use_cache", cacheInput.checked ? "true" : "false");

  setLoading(true);
  setFormMessage("");
  setStatus("Tracing");
  startElapsed();
  // A TRON trace reads transfers wallet by wallet and can run past two
  // minutes. Saying so after ten seconds is the difference between "working"
  // and "hung" for someone watching the status line.
  const slowStatus = window.setTimeout(() => {
    if (chainSelect && chainSelect.value === "tron") {
      setStatus("Reading TRON transfers, this can take two minutes");
    }
  }, 10000);
  try {
    const response = await fetch(`/api/analyze?${params.toString()}`, {
      headers: { Accept: "application/json" },
      signal: activeRequest.signal,
    });
    // A 502 from the platform is an HTML page, not our JSON, so asking it for
    // JSON printed a parse error at the reader. The content type decides.
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
      throw new Error(
        "The demo server did not answer, it may have been restarting or the trace was too big. Try a smaller block range.",
      );
    }
    const data = await response.json();
    if (!response.ok) {
      throw new Error(errorMessageFromPayload(data));
    }
    state.payload = data;
    state.lastRequest = caseRequestFromParams(params);
    state.expanded.clear();
    state.pinned.clear();
    state.selected = null;
    state.transform = null;
    state.candidateListExpanded = false;
    exportReportButton.disabled = false;
    cancelButton.disabled = true;
    // The ticker is stopped before the terminal status, not after it: a tick that
    // landed in between would leave "Tracing, 12s" as the last word on a finished
    // trace.
    stopElapsed();
    setStatus(data.metadata?.cache_status === "hit" ? "Cached" : "Ready");
    // A message from an earlier failed click sat on the page under a full report
    // from a later one, so the page said both "the analysis did not run" and
    // showed a case. The message belongs to the run that produced it.
    setFormMessage("");
    renderPayload(data);
    offerToSaveCase();
  } catch (error) {
    if (error.name === "AbortError") {
      stopElapsed();
      setStatus("Canceled");
      chart.className = "chart empty-state";
      chart.textContent = "Analysis canceled";
      return;
    }
    stopElapsed();
    setStatus("");
    hideSaveCaseOffer();
    setFormMessage(error.message || "The analysis failed. Try again.");
    exportReportButton.disabled = true;
    chart.className = "chart empty-state";
    chart.textContent = "The analysis did not run. The reason is under the Analyze button.";
  } finally {
    window.clearTimeout(slowStatus);
    stopElapsed();
    activeRequest = null;
    setLoading(false);
    cancelButton.disabled = true;
  }
}

// The case exists only in this tab. Say so, and say what signing in would change.
// The offer is advice, never a gate: the trace has already run and is all there.
const PENDING_CASE_KEY = "skelf.pendingCase";

/** The AnalyzeRequest behind a trace, rebuilt from the form it was run with. */
function caseRequestFromParams(params) {
  const request = { chain: params.get("chain") || "ethereum" };
  const target = params.get("target");
  if (target) request.target = target;
  const from = Number(params.get("from_block"));
  request.from_block = Number.isFinite(from) ? from : 0;
  const to = params.get("to_block");
  request.to_block = to && to !== "latest" ? Number(to) : "latest";
  const depth = Number(params.get("max_depth"));
  if (Number.isFinite(depth)) request.max_depth = depth;
  return request;
}

function caseName(request) {
  const target = String(request.target || "case");
  const short = target.length > 12 ? `${target.slice(0, 6)}…${target.slice(-4)}` : target;
  const when = new Date().toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  return `${short} · ${when}`;
}

/** Keep the trace through the sign-in round trip, so it can be saved on return. */
function stashPendingCase() {
  if (!state.payload || !state.lastRequest) return false;
  // The payload travels, not only the request. Saving a re-run of the request
  // would hand the visitor a case they never saw - different numbers, and with
  // to_block=latest a different block window. If the trace is too large for the
  // browser's storage the request goes alone and the save says so afterwards,
  // rather than truncating the payload silently.
  try {
    localStorage.setItem(
      PENDING_CASE_KEY,
      JSON.stringify({ request: state.lastRequest, payload: state.payload, attempts: 0 }),
    );
    return true;
  } catch (error) {
    try {
      localStorage.setItem(
        PENDING_CASE_KEY,
        JSON.stringify({ request: state.lastRequest, payloadDropped: true, attempts: 0 }),
      );
      return true;
    } catch (inner) {
      return false;
    }
  }
}

/** The account module, once it has loaded. */
async function accountModule(timeoutMs) {
  const started = Date.now();
  while (!window.skelfAccount && Date.now() - started < timeoutMs) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  return window.skelfAccount || null;
}

/** After sign-in: save the trace the visitor just ran, and open it. */
async function resumePendingCase() {
  let pending = null;
  try {
    pending = JSON.parse(localStorage.getItem(PENDING_CASE_KEY) || "null");
  } catch (error) {
    pending = null;
  }
  if (!pending || !pending.request) return;
  // app.js loads before account.js, and this runs at the bottom of app.js, so
  // reading the global once found nothing and took the signed-out branch on a
  // page where the reader had just signed in. Wait for the module instead of
  // assuming it is there.
  const account = await accountModule(4000);
  const signedIn = account ? await account.signedIn() : false;
  if (!signedIn) return;
  // Three tries, then the entry goes. A save that keeps failing on every page
  // load is a stale key that re-runs an analysis forever, and a visitor who has
  // to sign in three times to clear it is worse served than one who loses it.
  const attempts = Number(pending.attempts || 0) + 1;
  const forget = () => localStorage.removeItem(PENDING_CASE_KEY);
  try {
    const response = await fetch("/api/cases", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({
        name: caseName(pending.request),
        request: pending.request,
        ...(pending.payload ? { payload: pending.payload } : {}),
      }),
    });
    if (!response.ok) {
      if (attempts >= 3 || (response.status >= 400 && response.status < 500)) forget();
      else localStorage.setItem(PENDING_CASE_KEY, JSON.stringify({ ...pending, attempts }));
      return;
    }
    const record = await response.json();
    forget();
    await openCase(record.case_id);
    setFormMessage(
      pending.payload
        ? "Saved to your account. It stays there until you delete it."
        : "Saved to your account, re-run from your request because this trace was too large to carry. It stays there until you delete it.",
    );
  } catch (error) {
    // The trace is still on screen; a failed save is not worth an error banner.
    if (attempts >= 3) forget();
    else localStorage.setItem(PENDING_CASE_KEY, JSON.stringify({ ...pending, attempts }));
  }
}

/** Show a saved case in the tracer. */
async function openCase(caseId) {
  const response = await fetch(`/api/cases/${encodeURIComponent(caseId)}`, {
    headers: { Accept: "application/json" },
    credentials: "same-origin",
  });
  if (!response.ok) return false;
  const record = await response.json();
  state.payload = record.payload;
  state.lastRequest = record.request;
  // A case stored with to_block "latest" keeps that word in its request, and
  // replaying it re-reads whatever the tip is now - a different window under the
  // same name, or a range the provider refuses outright. The window the case
  // actually ran on is in its payload, so a re-run reads that one and the page
  // says which before anyone presses go.
  const resolved = record.payload && record.payload.metadata ? record.payload.metadata : {};
  if (resolved.from_block != null && resolved.to_block != null) {
    state.lastRequest = {
      ...record.request,
      from_block: resolved.from_block,
      to_block: resolved.to_block,
    };
  }
  state.expanded.clear();
  state.pinned.clear();
  state.selected = null;
  state.transform = null;
  exportReportButton.disabled = false;
  // The form is what a re-run actually reads, so the resolved window goes into
  // the fields and not only into state: a reader pressing Analyze then replays
  // this case instead of asking the provider for whatever the tip is now.
  if (resolved.from_block != null && resolved.to_block != null) {
    const targetField = document.querySelector("#target");
    const fromField = document.querySelector("#from-block");
    const toField = document.querySelector("#to-block");
    const depthField = document.querySelector("#max-depth");
    if (targetField) targetField.value = String(state.lastRequest.target || "");
    if (fromField) fromField.value = String(resolved.from_block);
    if (toField) toField.value = String(resolved.to_block);
    if (depthField && state.lastRequest.max_depth != null) depthField.value = String(state.lastRequest.max_depth);
  }
  setStatus(
    resolved.from_block != null && resolved.to_block != null
      ? `Saved case - a re-run reads blocks ${resolved.from_block}-${resolved.to_block}, the window it was traced on`
      : "Saved case",
  );
  setFormMessage("");
  renderPayload(record.payload);
  hideSaveCaseOffer();
  return true;
}

async function openCaseFromUrl() {
  const caseId = new URLSearchParams(window.location.search).get("case");
  if (!caseId) return;
  await openCase(caseId);
}

// Whether this instance keeps its store. Read once, from the endpoint the page
// already has, so the sentence about saving can be true where it is printed.
async function demoStatus() {
  if (window.skelfDemo) return window.skelfDemo;
  try {
    const response = await fetch("/api/demo-status", { headers: { Accept: "application/json" } });
    window.skelfDemo = response.ok ? await response.json() : { publicDemo: false };
  } catch (error) {
    window.skelfDemo = { publicDemo: false };
  }
  return window.skelfDemo;
}

async function offerToSaveCase() {
  const offer = document.getElementById("save-case-offer");
  if (!offer) return;
  const account = window.skelfAccount;
  const signedIn = account ? await account.signedIn() : false;
  await demoStatus();
  const copy = document.getElementById("save-case-copy");
  const link = offer.querySelector(".save-case-link");
  const button = document.getElementById("save-case-button");
  offer.hidden = false;
  if (copy) {
    // One fact, one sentence. The panel, the demo banner and the API used to
    // make three different promises about the same store on the same screen.
    // The server's sentence when it has one: the panel and the API's refusal are
    // two surfaces describing one fact, and they disagreed on the same screen.
    const served = String((window.skelfDemo && window.skelfDemo.save_promise) || "").trim();
    const promise = served
      ? served
      : window.skelfCopy
        ? window.skelfCopy.savePromise({ publicDemo: Boolean(window.skelfDemo && window.skelfDemo.publicDemo) })
        : "It is saved to your account until you delete it, and only you can read it.";
    copy.textContent = signedIn
      ? `This trace is not saved yet. ${promise}`
      : `This trace is not saved. Sign in and it is kept on your account. ${promise}`;
  }
  if (link) link.hidden = signedIn;
  if (button) button.hidden = !signedIn;
}

// A signed-in visitor saves the trace they are looking at. Cases are on for
// signed-in accounts on the demo, so this is the button the copy has always
// promised and the one control that made the promise true.
const saveCaseButton = document.getElementById("save-case-button");
if (saveCaseButton) {
  saveCaseButton.addEventListener("click", async () => {
    if (!state.payload || !state.lastRequest) return;
    saveCaseButton.disabled = true;
    try {
      const response = await fetch("/api/cases", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({
          name: caseName(state.lastRequest),
          request: state.lastRequest,
          payload: state.payload,
        }),
      });
      if (!response.ok) {
        // The server knows why it refused - a busy demo, a full store - and
        // "try again in a moment" throws that away.
        let reason = "That case could not be saved.";
        try {
          reason = errorMessageFromPayload(await response.json());
        } catch (error) {
          reason = `That case could not be saved (${response.status}).`;
        }
        setFormMessage(reason);
        saveCaseButton.disabled = false;
        return;
      }
      const record = await response.json();
      state.lastRequest = record.request || state.lastRequest;
      hideSaveCaseOffer();
      setFormMessage("Saved to your account. It stays there until you delete it.");
    } catch (error) {
      setFormMessage("That case could not be saved: the connection failed before the server answered.");
      saveCaseButton.disabled = false;
    }
  });
}

// The offer used to be a link to /login with the trace only in memory, so the
// round trip lost the very thing it was offering to keep. The click keeps it.
const saveCaseLink = document.querySelector(".save-case-link");
if (saveCaseLink) {
  saveCaseLink.addEventListener("click", () => {
    stashPendingCase();
  });
}

function hideSaveCaseOffer() {
  const offer = document.getElementById("save-case-offer");
  if (offer) offer.hidden = true;
}

// A sentence that describes the order of the dispersal list is derived from the
// list here, at render time, and never read back from a payload an older build
// wrote. A case saved before the ordering changed carries the old claim, and the
// page then argued with itself: the paragraph said nearest first while the action
// above it still said value order. The one-band caveat is composed the same way.
const ORDERING_SENTENCE =
  "listed nearest first, by hops from the traced wallet and then by how many assets each wallet moved";
function copyForRender(line, candidateCount, coverage) {
  let text = String(line || "");
  // A total is a claim about what was read, so a stored total with no window is
  // finished here from the payload's coverage, on the same rule the server
  // writes: the count and the qualifier come from one object, so a case saved by
  // an older build cannot print "9 unique recipient addresses observed" as
  // though it had read the chain. A line the server already qualified does not
  // match, so nothing is said twice and the two surfaces cannot drift. Both
  // helpers live inside this function because the case-file build extracts
  // renderer functions by name, and a module-level const is out of its scope -
  // which is how the sample PDF failed to build the first time.
  const unqualifiedTotal = /^(\d+) unique recipient address(?:es)? observed\.?$/i;
  const qualifierForCoverage = (cover) => {
    if (!cover) return "";
    const read = Number(cover.blocks_read_for_tokens) || 0;
    const requested = Number(cover.blocks_requested) || 0;
    if (!read) return "";
    // The block range is not printed here: the payload carries no block numbers
    // of its own, and a range guessed from stored text is the kind of hand-typed
    // figure this file exists to avoid. The coverage block carries it.
    if (requested && read < requested) return `in the ${read} of ${requested} blocks read`;
    return `in the ${read} block${read === 1 ? "" : "s"} read`;
  };
  const total = unqualifiedTotal.exec(text.trim());
  if (total) {
    const qualifier = qualifierForCoverage(coverage);
    if (qualifier) {
      const count = Number(total[1]);
      text = `${count} unique recipient address${count === 1 ? "" : "es"} observed ${qualifier}.`;
    }
  }
  // Every wording an older build wrote for this claim, with the sentence that
  // replaced it. Actions and highlights both print stored text, so both are
  // derived here: a saved case argued with itself in two places at once - the
  // action above the list and the highlight above the table.
  text = [
    [/listed in value order, largest transfer first/gi, ORDERING_SENTENCE],
    [/listed largest first by the amount of the token this case followed/gi, ORDERING_SENTENCE],
    [/listed in value order/gi, ORDERING_SENTENCE],
    // The live saved case carries this sentence with a clause after it, not a
    // full stop, so the pattern must not require one: matching only the exact
    // sentence left the old claim printed on a page whose paragraph above it
    // already said nearest first.
    [/The value list below is in value order/gi, "The list below is nearest first"],
    [/value order and risk order answer different questions/gi, "this list and the risk ranking answer different questions"],
  ].reduce((current, [claim, replacement]) => current.replace(claim, replacement), text);
  // The count in that sentence is about the list, and the list can still change
  // after the sentence was written: the merge below removes a duplicate row. So
  // the number is taken from the list the document actually prints, which is the
  // last thing that can change it. A sentence saying five above a table of four
  // is the reader being told a row was dropped.
  if (candidateCount != null) {
    text = text.replace(/^(\d+) dispersal candidates?\b/i, (match, shown) =>
      String(shown) === String(candidateCount) ? match : `${candidateCount} dispersal candidates`,
    );
  }
  return text;
}

// One wallet, one row. A payload saved before the addresses were canonicalised
// can name the same wallet twice in two casings, and a reader then counts two
// suspects where the chain has one. The payload keeps both; every view prints one
// and says how many it combined.
function mergeCandidates(rows) {
  const byAddress = new Map();
  let combined = 0;
  for (const row of rows || []) {
    const key = String(row.address || "").toLowerCase();
    if (byAddress.has(key)) {
      combined += 1;
      continue;
    }
    byAddress.set(key, row);
  }
  return { rows: [...byAddress.values()], combined };
}

function combinedClause(combined) {
  if (!combined) return "";
  const subject = combined === 1 ? "One row was" : `${combined} rows were`;
  return ` ${subject} combined with another that named the same wallet in a different casing.`;
}

function renderPayload(payload) {
  renderStats(payload);
  renderMlRisk(payload.ml_risk, payload.metadata || {});
  renderReport(payload);
  renderFindings(payload.anomalies || [], payload.rule_outcomes || []);
  renderWarnings(payload.metadata?.warnings || []);
  renderChart(payload);
}

function renderGraphBanner(payload) {
  const metadata = payload.metadata || {};
  const graph = state.graph;
  const totalWallets = graph ? graph.nodes.length : 0;
  const shownWallets = graph ? graph.nodes.filter((node) => visibleWalletIds(graph).has(node.id)).length : 0;
  const opened = state.expanded.size;
  const timelineStart = metadata.timeline_start_at ? new Date(metadata.timeline_start_at).toLocaleString() : null;
  const timelineEnd = metadata.timeline_end_at ? new Date(metadata.timeline_end_at).toLocaleString() : null;
  graphBanner.className = "graph-banner";
  graphBanner.replaceChildren();

  const titleRow = document.createElement("div");
  titleRow.className = "graph-banner-head";

  const title = document.createElement("strong");
  title.textContent = payload.report?.title || "Graph";

  const sankeySummary = state.mode === "sankey" ? state.sankeySummary : null;
  const focusBtn = document.createElement("button");
  focusBtn.type = "button";
  focusBtn.className = "focus-control";
  focusBtn.textContent = sankeySummary
    ? `Sankey: ${sankeySummary.drawn} wallets drawn \u00b7 ${sankeySummary.grouped} grouped \u00b7 ${totalWallets} in the case`
    : `Focus: root + ${state.focusDepth} hop${state.focusDepth === 1 ? "" : "s"} \u00b7 ${shownWallets} of ${totalWallets} wallets`;
  focusBtn.title = "Click a wallet to open its neighbours. Click here to fold the graph back to the default focus.";
  focusBtn.addEventListener("click", () => resetFocus());

  titleRow.append(title, focusBtn);

  const summary = document.createElement("span");
  const timelineText =
    timelineStart || timelineEnd
      ? ` Blocks ${metadata.from_block}-${metadata.to_block}, ${timelineStart || "start"} to ${timelineEnd || "end"}.`
      : "";
  const openedText = opened && opened < 10 ? ` ${opened} wallet${opened === 1 ? "" : "s"} opened by hand.` : "";
  const groupingText = sankeySummary
    ? ` Sankey draws flow downstream of the root: ${sankeySummary.drawn} wallets drawn, ${sankeySummary.grouped} grouped into labelled buckets${
        sankeySummary.undrawn ? `, ${sankeySummary.undrawn} wallets that only send into the first hop are drawn in Node Link` : ""
      }.`
    : "";
  // Three numbers on one screen that do not reconcile - 46 nodes, 78 links, four
  // bars drawn - read as a contradiction. They count different things, and the
  // sentence says which is which instead of leaving the reader to work it out.
  const nodeCount = Number(metadata.graph_node_count || 0);
  const linkCount = Number(metadata.graph_link_count || 0);
  const drawnNow = sankeySummary ? sankeySummary.drawn : shownWallets;
  // A drawn wallet whose only transfer has its other end outside the blocks read
  // has no line to anywhere, and on the canvas that reads as a broken graph
  // rather than a partial one. The sentence says which it is and how many.
  const unconnected = (() => {
    if (!graph) return 0;
    const drawn = visibleWalletIds(graph);
    const touched = new Set();
    graph.edges.forEach((edge) => {
      if (!drawn.has(edge.source) || !drawn.has(edge.target)) return;
      touched.add(edge.source);
      touched.add(edge.target);
    });
    let count = 0;
    drawn.forEach((id) => {
      if (!touched.has(id)) count += 1;
    });
    return count;
  })();
  const unconnectedText = unconnected
    ? ` ${countText(unconnected, "wallet")} in this view ${agreeText(unconnected, "has", "have")} no line: the other end of ${agreeText(unconnected, "its", "their")} only transfer is outside the blocks read.`
    : "";
  const reconciliation =
    nodeCount > 0 && drawnNow < nodeCount
      ? ` The counters above count every address and transfer the trace read (${nodeCount} nodes, ${linkCount} links); the canvas draws ${drawnNow} of ${totalWallets} wallets, the ones that carry the case.`
      : "";
  // The report panel below carries the profile's own summary line. Printing it
  // here too put the same sentence on one screen twice, so the banner keeps only
  // what this case adds: the timeline, the reading hint and the counters.
  // A single-transaction window is the strongest thing this case can say, so it
  // is said plainly rather than left for the reader to infer from a repeated hash.
  const single = singleTransaction(payload);
  const drawn = state.drawnView;
  const bandWord = drawn && drawn.mode === "sankey" ? "bands" : "links";
  const viewText = drawn
    ? ` This view draws ${drawn.wallets} wallet${drawn.wallets === 1 ? "" : "s"} and the ${drawn.links} ${bandWord} between them.`
    : "";
  const singleText = single
    ? single.transfers
      ? `Every link here comes from one transaction: ${single.transfers} transfers read whole, counted as ${single.links} links in the case because each one passes through the transaction.${viewText}`
      : `Every link here comes from one transaction, counted as ${single.links} links in the case.${viewText}`
    : "";
  const bannerText = [
    singleText,
    timelineText,
    "Click a wallet to open its neighbours.",
    openedText,
    groupingText,
    reconciliation,
    unconnectedText,
  ]
    .filter(Boolean)
    .join(" ")
    .trim();
  summary.textContent = bannerText;
  summary.hidden = !bannerText;
  graphBanner.append(titleRow, summary);
}

/**
 * The model note, with the fallback-source sentence where it belongs.
 *
 * history_fallback_note is the payload's own sentence, rendered verbatim: the ML
 * side owns the wording and the count, the page owns where it appears. It goes
 * directly after the wider-history sentence, because one says these scores rest
 * on wider history and the other says most of them rest on a different provider
 * than the rest of the list. Apart, the first reads as if every score came from
 * one source, which is the thing the second exists to qualify.
 */
function mlNoteText(ml) {
  const withFallback = mlNoteWithFallback(ml);
  const retried = ml.history_retry_note;
  if (!retried) return withFallback;
  return withFallback ? `${withFallback} ${retried}` : retried;
}

function mlNoteWithFallback(ml) {
  const note = String(ml.note || "");
  const fallback = ml.history_fallback_note;
  if (!fallback) return note;
  const anchor = "were scored on their wider fetched history";
  const at = note.indexOf(anchor);
  const end = at === -1 ? -1 : note.indexOf(".", at);
  if (end === -1) return note ? `${note} ${fallback}` : fallback;
  return `${note.slice(0, end + 1)} ${fallback}${note.slice(end + 1)}`;
}

/**
 * The model's own flag, in the words a reader needs.
 *
 * The artifact carries provisional: true and the card explains what it means,
 * but neither is where a reader meets a score. The flag is only worth carrying
 * if the ranking says it, and the fact that matters is not the word: it is the
 * number beside it. The false-positive measurement was re-taken on the shipped
 * build on 30 December 2026 and came out worse than the probe it replaced, so
 * the sentence states the figure rather than pointing at a measurement the
 * reader cannot see.
 */
const PROVISIONAL_SENTENCE =
  "The model is provisional. On 177 ordinary wallets it never saw, 7.3% land in the higher band, " +
  "against 49.7% of scam wallets in the same set - measured on the shipped artifact on 30 December " +
  "2026, on full histories. It is an evaluation of the model, not a figure this case produced.";

function renderMlRisk(ml, metadata = {}) {
  const panel = document.querySelector("#ml-panel");
  const hopBox = document.querySelector("#ml-exit-hop");
  const list = document.querySelector("#ml-ranking");
  const note = document.querySelector("#ml-note");
  const caveat = document.querySelector("#ml-caveat");
  const provisional = document.querySelector("#ml-provisional");
  if (!panel || !hopBox || !list || !note || !caveat) return;

  if (!ml) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  state.exitHop = ml.exit_hop ? ml.exit_hop.address.toLowerCase() : null;
  hopBox.replaceChildren();
  list.replaceChildren();

  // The reading guide beside the graph tells a reader that a ranking exists and
  // that the scores are a ranking signal. On a chain the model does not rank,
  // neither sentence describes anything the page shows, so both go with it.
  const ranked = (ml.ranking || []).length > 0;
  const guideRanking = document.querySelector("#guide-ranking");
  const guideScores = document.querySelector("#guide-scores");
  if (guideRanking) guideRanking.hidden = !ranked;
  if (guideScores) guideScores.hidden = !ranked;

  if (ml.exit_hop) {
    const eyebrow = document.createElement("span");
    eyebrow.className = "eyebrow";
    eyebrow.textContent = "Exit hop";
    const address = document.createElement("code");
    address.textContent = ml.exit_hop.address;
    const meta = document.createElement("span");
    meta.className = "hop-meta";
    // The hop is one block and one wallet, and several assets can leave in it.
    // The line names the one that carries the most value and says how many went
    // with it: on the Relay case 23 tokens and 1 native transfer left in the
    // same block, and naming 0.00501 AAVE over the 53.4457 ETH beside it was a
    // true statement that read as a false one.
    const together = Number(ml.exit_hop.assets_in_hop || 0);
    const others = together > 1 ? `, one of ${together} assets that left for this wallet in that block` : "";
    meta.textContent = `${formatAmount(ml.exit_hop.amount)} ${ml.exit_hop.token_symbol}${nativeMark(ml.exit_hop.asset_standard)} left at block ${ml.exit_hop.block_number}${others}`;
    hopBox.append(eyebrow, address, meta);
    if (ml.exit_hop.entity) {
      // A hop that lands on a named wallet reads as what it is. An exchange hot
      // wallet is where the money stopped, not a suspect, and a mixer or a
      // sanctioned address is a harder fact than any score on the page.
      const hopEntity = entityChip(ml.exit_hop.entity, "hop-entity");
      hopBox.append(hopEntity);
      const hopNote = entityNoteText(ml.exit_hop.entity);
      if (hopNote) {
        const note = document.createElement("span");
        note.className = "hop-meta";
        note.textContent = hopNote;
        hopBox.append(note);
      }
    }
  } else {
    const empty = document.createElement("span");
    empty.className = "hop-meta";
    const transfers = Number(metadata.decoded_event_count || 0);
    empty.textContent =
      transfers === 0
        ? "No transfers from this wallet appeared in the blocks read, so there is no exit hop to report."
        : "No exit hop: every transfer out landed on an exchange or a contract.";
    hopBox.append(empty);
  }

  caveat.textContent = ml.window_only_note || "";
  caveat.hidden = !ml.window_only_note;

  // Where the model cannot separate wallets, the page does not number them. The
  // order among equal scores is the engine's tie-break, and printing 1..n turns
  // that into a finding the model never made.
  const ranking = ml.ranking || [];
  const tieGroups = window.skelfCopy ? window.skelfCopy.tiedRanks(ranking).groups : [];
  const bandAt = new Map();
  tieGroups.forEach((ranks) => bandAt.set(ranks[0], ranks));
  const ordered = [];
  ranking.forEach((row, position) => {
    const rank = position + 1;
    const band = bandAt.get(rank);
    if (band) {
      const note = document.createElement("li");
      note.className = "rank-heading rank-band-note";
      note.textContent = `Indistinguishable to the model: ${band.length} wallets on the same score, shown in no order.`;
      ordered.push(note);
    }
    const rendered = renderRankRow(row);
    if (band) {
      // Every row in the band loses its number, so nothing in the band reads as
      // first, second or third.
      const index = rendered.querySelector(".rank-index");
      if (index) index.textContent = "\u2013";
      rendered.classList.add("rank-tied");
    }
    ordered.push(rendered);
  });
  list.replaceChildren(...ordered);
  // The band is a position in this case's order, not a severity grade: five rows
  // can all read "ranked higher" and still be in an order. The note used to tell
  // the reader to ignore a "high risk" label that no longer exists on any row.
  if ((ml.ranking || []).length > 1) {
    const orderNote = document.createElement("li");
    orderNote.className = "rank-heading rank-order-note";
    orderNote.textContent =
      "Ordered by score, highest first. The score is this model's position for each wallet against the others " +
      "in this case, not a finding about it: read the order, and ranked lower does not mean a wallet was " +
      "uninvolved.";
    list.prepend(orderNote);
  }
  // A ranking whose top rows are inside the fourth decimal is not ordering
  // anything a reader can act on. Two rows printing the same score under a list
  // that claims to rank them is the contradiction; the sentence states the spread.
  const scoredRows = (ml.ranking || []).filter((row) => Number.isFinite(row.score));
  if (scoredRows.length > 1) {
    const buckets = new Map();
    scoredRows.forEach((row) => {
      const key = row.score.toFixed(4);
      buckets.set(key, (buckets.get(key) || 0) + 1);
    });
    const tied = [...buckets.values()].filter((n) => n > 1).reduce((a, b) => a + b, 0);
    if (tied >= 2) {
      const top = scoredRows[0].score.toFixed(4);
      const bottom = scoredRows[scoredRows.length - 1].score.toFixed(4);
      const resolution = document.createElement("li");
      resolution.className = "rank-heading rank-resolution";
      // Not "the model's own order": on an equal score the order is the
      // tie-break, which is the address. Read as one band, and the order inside
      // the band means nothing.
      resolution.textContent = `Scores run ${bottom} to ${top}. ${tied} of these ${scoredRows.length} print the same at four decimals, so read those as one band: the order between them is a fixed tie-break, not a judgement.`;
      list.append(resolution);
    }
  }
  // A native-value case has no score to show, so it carries a stated structural
  // order instead: what each wallet received and sent, and why it sits where it
  // sits. Rendering it here keeps one panel for "which wallet do I read first".
  const structural = ml.structural_order || [];
  if (structural.length) {
    const heading = document.createElement("li");
    heading.className = "rank-heading";
    heading.textContent = "Ordered by structure, not scored";
    list.append(heading, ...structural.map(renderStructuralRow));
  }
  const recipients = ml.recipients || [];
  if (recipients.length) {
    const heading = document.createElement("li");
    heading.className = "rank-heading";
    const total = ml.recipients_total || recipients.length;
    const shown = total > recipients.length ? ` (${recipients.length} largest of ${total})` : "";
    heading.textContent = `${countText(total, "wallet")} received and did nothing else, so ${agreeText(
      total,
      "it carries",
      "they carry",
    )} no score${shown}`;
    list.append(heading, ...recipients.map(renderRecipientRow));
  }
  // "Ranking signal, not a probability" is a label for a list of scores. On a
  // chain with no ranking the note that says so opens the panel instead, rather
  // than a sentence describing a signal the panel does not show.
  // With nothing read, the money panel already says so; repeating it here would
  // be the same sentence twice on one page.
  const nothingRead = Number(metadata.decoded_event_count || 0) === 0;
  note.textContent = nothingRead
    ? ""
    : ranked
      ? `Ranking signal, not a probability. ${mlNoteText(ml)}`
      : mlNoteText(ml);

  // The flag sits with the scores, because it is a statement about them. A
  // chain with no ranking has no score to qualify.
  if (provisional) {
    provisional.textContent = ranked && ml.provisional ? PROVISIONAL_SENTENCE : "";
    // A page that numbers wallets 1 to 7 where the model cannot separate them is
    // the same defect as a sentence that names a token the payload does not have.
    // The band note is printed beside the rows that lost their numbers, by the
    // same code that removed them, so the disclosure and the numbers change
    // together rather than one before the other.
    provisional.hidden = !(ranked && ml.provisional);
    // The share that qualifies "high risk" belongs beside the sentence that says
    // to read the order, not 1,400px below it in the panel. Same element, moved.
    const orderNote = list.querySelector(".rank-order-note");
    if (orderNote && !provisional.hidden) orderNote.append(provisional);
  }
}

// What a wallet is, beside how it scored. The label file names the entity and
// the source it came from; the page shows both, because "Binance 14" and
// "Binance 14, read 2026-12-30" are different claims about today.
const ENTITY_KIND_WORDS = {
  exchange: "exchange wallet",
  custodian: "custodian wallet",
  mixer: "mixer",
  bridge: "bridge contract",
  sanctioned: "sanctioned address",
  scam: "reported scam address",
};
// Kinds where a high score is a fact about the flow, not about the operator.
const ENTITY_INFRASTRUCTURE = new Set(["exchange", "custodian", "bridge"]);

function entitySummary(entity) {
  const kind = ENTITY_KIND_WORDS[entity.kind] || entity.kind;
  const read = entity.retrieved_at ? ` \u00b7 read ${entity.retrieved_at}` : "";
  return `${entity.name} \u00b7 ${kind}${read}`;
}

function entityTitle(entity) {
  const source = entity.source_url ? ` \u2014 ${entity.source_url}` : "";
  return `${entity.label || entity.name}${source}`;
}

function entityChip(entity, className) {
  const chip = document.createElement("span");
  chip.className = className || "rank-entity";
  chip.textContent = entitySummary(entity);
  chip.title = entityTitle(entity);
  return chip;
}

// The same fact in a string, for the case file, which is built as HTML rather
// than as elements.
function entityFileLine(entity) {
  const kind = ENTITY_KIND_WORDS[entity.kind] || entity.kind;
  // The same separator as the panel chip: the two are read side by side, and one
  // of them saying " · read" while the other says ", read" looks like two facts.
  const read = entity.retrieved_at ? ` \u00b7 read ${entity.retrieved_at}` : "";
  const title = entity.source_url ? ` title="${escapeHtml(entityTitle(entity))}"` : "";
  return `<div class="file-entity"${title}>${escapeHtml(entity.name)} \u00b7 ${escapeHtml(kind)}${escapeHtml(read)}</div>`;
}

function entityNoteText(entity) {
  if (ENTITY_INFRASTRUCTURE.has(entity.kind)) {
    return "Value stopped at this operator's wallet, so this is not a suspect: a freeze request goes to them.";
  }
  return "";
}

function renderRecipientRow(row) {
  const item = document.createElement("li");
  item.className = "rank-row rank-recipient";

  const badge = document.createElement("span");
  badge.className = "rank-index";
  badge.textContent = "--";

  const body = document.createElement("div");
  body.className = "rank-body";
  const address = document.createElement("code");
  address.className = "rank-address";
  address.textContent = shortAddress(row.address);
  address.title = row.address;
  const meta = document.createElement("span");
  meta.className = "rank-meta";
  const hops = row.hops_from_exit_hop
    ? ` \u00b7 ${row.hops_from_exit_hop} hop${row.hops_from_exit_hop > 1 ? "s" : ""} from exit`
    : "";
  meta.textContent = `received ${formatAmount(row.amount)} ${row.token_symbol} at block ${row.block_number}${hops}`;
  const why = document.createElement("span");
  why.className = "rank-drivers";
  why.textContent = "received only, not scored";
  // Same order as the ranked rows: what the wallet is sits under what it did,
  // and the reading of the row follows it.
  body.append(address, meta);
  if (row.entity) body.append(entityChip(row.entity));
  body.append(why);

  item.append(badge, body);
  return item;
}

const STRUCTURAL_ROLE_LABELS = {
  holds_value: "Holds value from this case",
  passed_value_on: "Received and paid on",
  funded_the_case: "Only paid into the case",
};

function renderStructuralRow(row) {
  const item = document.createElement("li");
  item.className = "rank-row";

  const index = document.createElement("span");
  index.className = "rank-index";
  index.textContent = String(row.rank).padStart(2, "0");

  const body = document.createElement("div");
  body.className = "rank-body";
  const address = document.createElement("code");
  address.className = "rank-address";
  address.textContent = shortAddress(row.address);
  address.title = row.address;
  const meta = document.createElement("span");
  meta.className = "rank-meta";
  const hops = row.hops_from_root
    ? ` \u00b7 ${row.hops_from_root} hop${row.hops_from_root > 1 ? "s" : ""} from the traced wallet`
    : "";
  meta.textContent = `${STRUCTURAL_ROLE_LABELS[row.role] || row.role}${hops}`;
  const why = document.createElement("span");
  why.className = "rank-drivers";
  why.textContent = row.justification;
  body.append(address, meta, why);
  if (row.entity) body.append(entityChip(row.entity));
  if (row.partial_note) {
    // The totals on this row are sums over the rows the case kept. A partial
    // value must not read as a whole one, so the row says it itself.
    const partial = document.createElement("span");
    partial.className = "rank-evidence";
    partial.textContent = row.partial_note;
    body.append(partial);
  }
  item.append(index, body);
  return item;
}

function renderRankRow(row) {
  const item = document.createElement("li");
  item.className = "rank-row";

  const index = document.createElement("span");
  index.className = "rank-index";
  index.textContent = String(row.rank).padStart(2, "0");

  const body = document.createElement("div");
  body.className = "rank-body";
  const address = document.createElement("code");
  address.className = "rank-address";
  address.textContent = shortAddress(row.address);
  address.title = row.address;
  const meta = document.createElement("span");
  meta.className = "rank-meta";
  const hops = row.hops_from_exit_hop
    ? ` \u00b7 ${row.hops_from_exit_hop} hop${row.hops_from_exit_hop > 1 ? "s" : ""} from exit`
    : "";
  // How long the list of transfers behind this score was. Every row carries it,
  // because a score is a function of that list and the reader cannot judge one
  // without knowing the other.
  const transfers = Number.isFinite(row.transfers_used)
    ? ` \u00b7 ${row.transfers_used} transfer${row.transfers_used === 1 ? "" : "s"}`
    : "";
  // Which provider read this wallet's widened history, and whether it was a
  // fallback. A score built on a stand-in provider is a different claim from
  // one built on the primary, and the row is where the reader meets it.
  const provider = row.history_source
    ? ` \u00b7 history from ${row.history_source}${
        row.history_fallback_from ? ` (fallback from ${row.history_fallback_from})` : ""
      }`
    : "";
  // The same words in the card as in the case file: a band is where the model
    // put the wallet in this case's order, not a grade of guilt.
    const bandLabel = String(row.band || "").toLowerCase() === "high"
      ? "ranked higher"
      : String(row.band || "").toLowerCase() === "low"
        ? "ranked lower"
        : `${row.band} band`;
    meta.textContent = `${bandLabel}${hops}${transfers}${provider}`;
  const drivers = document.createElement("span");
  drivers.className = "rank-drivers";
  const ordered = [...(row.drivers || [])].sort((a, b) => b.contribution - a.contribution);
  // What moved the score, in words. The contribution is a log-odds number: in a
  // row it read as a quantity ("number of transfers -7.15"), which is neither the
  // count nor anything a reader can act on. The case file prints the numbers for
  // a charge sheet; this row says which way they pushed.
  const raised = ordered.filter((driver) => driver.contribution >= 0).map((driver) => driver.label);
  const lowered = ordered.filter((driver) => driver.contribution < 0).map((driver) => driver.label);
  const parts = [];
  if (raised.length) parts.push(`raised by ${raised.slice(0, 2).join(" and ")}`);
  if (lowered.length) parts.push(`lowered by ${lowered.slice(0, 2).join(" and ")}`);
  drivers.textContent = parts.length ? `Score ${parts.join("; ")}` : "";
  body.append(address, meta);
  if (row.entity) {
    // Attribution sits beside the score, never instead of it: the row still
    // ranks where it ranked, and now says who the wallet belongs to.
    body.append(entityChip(row.entity));
  }
  body.append(drivers);
  if (row.evidence_note) {
    const evidence = document.createElement("span");
    evidence.className = "rank-evidence";
    evidence.textContent = row.evidence_note;
    body.append(evidence);
  }

  const score = document.createElement("span");
  score.className = "rank-score";
  // Four decimals, the same as the case file: at two, four different scores all
  // print as 1.00 and the strongest claim on the page becomes a rounding.
  score.textContent = row.score.toFixed(4);
  const scoreLabel = document.createElement("span");
  scoreLabel.textContent = "score";
  score.append(scoreLabel);

  const bar = document.createElement("div");
  bar.className = "rank-bar";
  const fill = document.createElement("i");
  fill.style.setProperty("--score", `${Math.round(row.score * 100)}%`);
  bar.append(fill);

  item.append(index, body, score, bar);
  return item;
}

function dedupeFindings(findings) {
  const seen = new Set();
  return (findings || []).filter((finding) => {
    const key = `${finding.type}|${finding.node || ""}|${finding.description}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function shortAddress(value) {
  const text = String(value || "");
  return text.length > 16 ? `${text.slice(0, 8)}\u2026${text.slice(-6)}` : text;
}

/**
 * The partial note, with the fact first.
 *
 * The sentence is accurate and it names both causes, but on its own it reads as
 * a caption under the number: italic grey, last word "partial". A reader takes
 * "$207,545.11 routed in 1 hop" and stops. The tag puts the qualification before
 * the sentence, in the accent the page already uses for a qualified result.
 */
function partialNote(note) {
  const text = note || "Computed from partial transfer data.";
  return `<span class="partial-tag">Partial</span>${escapeHtml(text)}`;
}

/**
 * What this trace cannot prove, in the words an investigator would use.
 *
 * Coverage, conservation and forward attribution were computed on every case and
 * shipped in the payload while the page showed none of them, so the caveats the
 * product is built on were invisible to the person reading the case. The three
 * answers belong together: what the fetch never reached, which wallet totals do
 * not reconcile, and how much of the value is placed on a specific transfer.
 *
 * One function feeds the report card, the JSON export and the printed report, so
 * the three cannot drift apart. Every line is a plain statement of a limit, and
 * a case with nothing to declare says so rather than staying silent.
 */
function provenanceLines(payload) {
  const lines = [];
  // What this trace reads at all, and what a case spanning several assets can
  // say. Both are stated limits rather than findings, and both were silent
  // before: an unread standard looked like a case with nothing in it.
  if (window.skelfCopy) {
    lines.push(window.skelfCopy.statedLimits());
    const multi = window.skelfCopy.multiAssetSentence({
      valueRead: payload.value_read || [],
      stablecoins: ["USDT", "USDC", "DAI", "TUSD", "BUSD", "FDUSD", "USDD", "PYUSD", "USDP", "GUSD", "USDE"],
    });
    if (multi) lines.push(multi);
    // The sentence comes from the case when the case carries it, so the API and
    // the page say the same thing about the same count. The local fallback only
    // speaks for a payload made before the server composed it.
    const statedDust = (payload.metadata && payload.metadata.graph_dust_note) || "";
    const dustNote = statedDust || window.skelfCopy.graphDustNote({
      dustCount: payload.trail ? payload.trail.dust_count : 0,
      tokenSymbol: payload.trail ? payload.trail.token_symbol : "",
    });
    if (dustNote) lines.push(dustNote);
  }
  const coverage = payload.coverage || null;
  const conservation = payload.conservation || null;
  const trail = payload.trail || null;

  // A token whose symbol could not be read is reported by the client as a
  // TKN- placeholder. That is a debugging handle, not a word to put in a
  // sentence an investigator reads, so it becomes plain "tokens".
  const tokenLabel = (symbol) => {
    const text = String(symbol || "");
    return !text || text.startsWith("TKN-") ? "tokens" : text;
  };

  const transfersRead = Number(payload?.metadata?.decoded_event_count || 0);

  if (coverage) {
    // A window the cap cut is the largest single caveat a case can carry: most of
    // the blocks were never asked about, so every total here is a floor. The
    // payload states it with numbers; the case file prints it first, before the
    // wallet-level coverage, because it bounds everything below it.
    if (coverage.window_cut_note) {
      lines.push(coverage.window_cut_note);
    }
    const seen = Number(coverage.wallets_discovered) || 0;
    const unqueried = Number(coverage.wallets_not_queried) || 0;
    const share = Number(coverage.inflow_from_unqueried_share) || 0;
    if (unqueried > 0) {
      const percent = Math.round(share * 100);
      lines.push(
        `${countText(unqueried, "wallet")} of the ${seen} wallets this trace saw ` +
          `${agreeText(unqueried, "was", "were")} never fetched, so nothing below ` +
          `${agreeText(unqueried, "it", "them")} is proven.` +
          (percent > 0 ? ` ${percent}% of what arrived at the traced wallet came from wallets we did not read.` : ""),
      );
    } else if (seen && transfersRead > 0) {
      lines.push(`All ${seen} wallets this trace saw were fetched.`);
    }
    // By wallet, not by record. One wallet that hits both the page budget and the
    // row cap leaves two records, which is right as a record and wrong as a
    // count: a person would say one wallet. The reasons stay on the records.
    const truncatedByWallet = new Map();
    (coverage.truncated || []).forEach((row) => {
      const key = String(row.address || "").toLowerCase();
      const reasons = truncatedByWallet.get(key) || { address: row.address, reasons: [] };
      if (row.reason && !reasons.reasons.includes(row.reason)) reasons.reasons.push(row.reason);
      truncatedByWallet.set(key, reasons);
    });
    if (truncatedByWallet.size) {
      const wallets = [...truncatedByWallet.values()];
      const named = wallets.slice(0, 3).map((row) => shortAddress(row.address)).join(", ");
      lines.push(
        `${countText(wallets.length, "wallet")} ${agreeText(wallets.length, "had its", "had their")} transfer list cut at the ` +
          `row or page budget, so ${agreeText(wallets.length, "its totals are", "their totals are")} partial: ` +
          `${named}${wallets.length > 3 ? `, and ${wallets.length - 3} more.` : "."}`,
      );
    }
  }

  // What the trace reads at all. Every wallet in a case was found by a transfer
  // this trace read, so a wallet that only signed a transaction is absent from
  // it. Left unsaid, that absence reads as a finding - "we looked at the way out
  // and there was nothing there" - when it is a limit of the read. The sentence
  // is unconditional for the same reason: a case with nothing else to declare
  // still has to say which question it did not ask.
  const signerRead = Boolean(payload?.metadata?.signer_read);
  lines.push(
    signerRead
      ? "This case was read from transfers and from the signatures on them, so a wallet that only signed is here when it signed a transfer this trace read."
      : "This case was read from transfers only. A wallet that only signed a transaction, and neither sent nor received a transfer of its own, is not in it: a way out of the wallet that leaves as a signature alone does not appear here.",
  );

  if (conservation) {
    const token = tokenLabel(conservation.token_symbol);
    const needing = Number(conservation.wallets_needing_opening_balance) || 0;
    const lookups = Number(conservation.balance_lookups) || 0;
    const unexplained = conservation.unexplained_wallets || [];
    if (needing > 0 && !lookups) {
      lines.push(
        `${countText(needing, "wallet")} ${agreeText(needing, "moves", "move")} out more ${token} than the transfers we ` +
          "saw bring in. The balance before the window is not read on this chain, so conservation is unknown rather " +
          "than broken.",
      );
    }
    if (unexplained.length) {
      const named = unexplained.slice(0, 3).map((address) => shortAddress(address)).join(", ");
      lines.push(
        `${countText(unexplained.length, "wallet")} still ${agreeText(unexplained.length, "moves", "move")} out more than ` +
          `${agreeText(unexplained.length, "its", "their")} opening balance plus inflow explains: ` +
          `${named}${unexplained.length > 3 ? `, and ${unexplained.length - 3} more.` : "."}`,
      );
    }
    if (!needing && !unexplained.length && transfersRead > 0) {
      // With nothing read, nothing reconciled: the sentence would be a claim
      // about transfers that are not in the case.
      lines.push(`Every wallet's inflow and outflow reconcile for ${token}, the token carrying most of this case.`);
    }
  }

  if (trail) {
    const hops = (trail.hops || []).length;
    const rootOutflow = Number(trail.root_outflow) || 0;
    const attributed = Number(trail.attributed_value) || 0;
    // The trail walks one token at a time, so every sentence about it names the
    // token it walked. A token whose symbol could not be read arrives as a TKN-
    // placeholder, which is a debugging handle, so it is described instead.
    const symbol = String(trail.token_symbol || "");
    const named = Boolean(symbol) && !symbol.startsWith("TKN-");
    // "the token carrying most of this case" named nothing: the unit line under
    // the canvas names the token, so this sentence uses the same name.
    const followed = named ? symbol : amountUnitName(payload).name || "the token carrying most of this case";
    const transferNoun = named ? `${symbol} transfer` : "transfer of it";

    // Built by a pure function so a test can hand it a payload and read what it
    // says. Every sentence this report has got wrong was one that interpolated
    // a field whose meaning had changed, and none of them was reachable by a test
    // while it was inline here.
    const trailLine = window.skelfCopy
      ? window.skelfCopy.trailSentence({
          hops,
          rootOutflow,
          attributedValue: attributed,
          attributedDepth: trail.attributed_depth,
          transfersRead,
          dustThreshold: trail.dust_threshold,
          followed,
          named,
          tokenSymbol: symbol,
        })
      : "";
    if (trailLine) lines.push(trailLine);
    if (window.skelfCopy) {
      const total = window.skelfCopy.trailTotalSentence({
        valueOnTrail: trail.value_on_trail,
        rootOutflow,
      });
      if (total) lines.push(total);
    }

    // What the wallet moved in tokens the trail did not follow. Without this the
    // line above reads as "the wallet sent nothing", which is what it claimed on
    // a case whose only outflows were twelve NFTs: the walk cannot see them, and
    // saying which value sits outside it is the more useful fact.
    const others = (trail.other_outflows || []).filter(
      (row) => String(row.token_symbol || "").toLowerCase() !== symbol.toLowerCase(),
    );
    if (others.length) {
      const described = others
        .slice(0, 3)
        .map((row) => {
          const nft =
            row.asset_standard === "ERC721" ? " (ERC-721, each counted as one rather than as an amount)" : "";
          return `${countText(row.transfer_count, `${row.token_symbol} transfer`)}${nft}`;
        })
        .join(", ");
      lines.push(
        `The traced wallet also moved ${described} out of it in this window, which the walk did not follow, so the line ` +
          "above says nothing about where that value went.",
      );
    }
    const dust = (trail.dust_links || []).length;
    if (dust) {
      lines.push(
        `${countText(dust, "dust transfer")} landed within seconds of a large payout from the same wallet. They carry no value worth ` +
          "tracing, but they tie the tagged address to that payout.",
      );
    }
  }

  return lines;
}

function renderReport(payload) {
  const report = payload?.report;
  if (!report) {
    reportPanel.className = "report-panel muted";
    reportPanel.textContent = "None";
    return;
  }
  reportPanel.className = "report-panel";
  const title = document.createElement("strong");
  title.textContent = report.title;
  const summary = document.createElement("p");
  summary.textContent = report.summary;
  // The paragraph a complainant reads first, before the profile's own summary.
  if (report.plain_summary) {
    const plain = document.createElement("p");
    plain.className = "plain-summary";
    plain.textContent = report.plain_summary;
    reportPanel.append(plain);
  }
  const metricGrid = document.createElement("div");
  metricGrid.className = "mini-metrics";

  metricGrid.replaceChildren(...Object.entries(report.key_metrics || {}).map(([key, value]) => {
    const metric = document.createElement("div");
    const label = document.createElement("span");
    const strong = document.createElement("strong");
    label.textContent = titleCase(key);
    strong.textContent = value === null || value === undefined ? "n/a" : String(value);

    // Feature 2: Dispersal Candidate Count card is expandable
    if (key === "dispersal_candidate_count" && report.ranked_dispersal_candidates?.length) {
      const listed = mergeCandidates(report.ranked_dispersal_candidates);
      metric.classList.add("interactive");
      // The card counts the list the reader is given, not the list the payload
      // stored: the merge can remove a row, and a card reading five above four
      // rows is the reader being told a row went missing.
      strong.textContent = String(listed.rows.length);
      label.textContent = listed.combined
        ? `Dispersal Candidates (${listed.rows.length} after the merge) ▾`
        : "Dispersal Candidates ▾";
      metric.title = listed.combined
        ? `Counts the merged list: ${listed.combined} row(s) named the same wallet in a different casing`
        : "Click to toggle the candidate list";
      metric.addEventListener("click", () => {
        state.candidateListExpanded = !state.candidateListExpanded;
        renderReport(payload);
      });
    }

    metric.append(label, strong);
    return metric;
  }));

  // Declared before both blocks: the highlights use it too, and a const used
  // above its declaration is a ReferenceError that takes the whole report off
  // the page - which is exactly what shipped for two minutes.
  const mergedForCount = mergeCandidates(report.ranked_dispersal_candidates).rows.length;
  const highlights = document.createElement("div");
  highlights.className = "report-lines";
  highlights.replaceChildren(...(report.highlights || []).map((line) => copyForRender(line, mergedForCount, payload.coverage)).map((line) => {
    const item = document.createElement("p");
    item.textContent = line;
    return item;
  }));

  const actions = document.createElement("div");
  actions.className = "report-lines compact";
  actions.replaceChildren(...(report.recommended_actions || []).map((line) => copyForRender(line, mergedForCount, payload.coverage)).map((line) => {
    const item = document.createElement("p");
    item.textContent = line;
    return item;
  }));

  reportPanel.replaceChildren(title, summary, metricGrid);
  const pageMerge = mergeCandidates(report.ranked_dispersal_candidates || []);
  if (pageMerge.combined) {
    // Above the toggle, because a reader who never opens the list still needs to
    // know why the card's number and the payload's differ.
    const mergeNote = document.createElement("p");
    mergeNote.className = "dispersal-note";
    mergeNote.textContent = `The candidate list is merged: ${pageMerge.combined} row(s) named the same wallet in a different casing, so the table prints ${pageMerge.rows.length}.`;
    reportPanel.append(mergeNote);
  }

  // Feature 2: Expandable Candidate List container
  if (state.candidateListExpanded && report.ranked_dispersal_candidates?.length) {
    const candidateContainer = document.createElement("div");
    candidateContainer.className = "dispersal-list-container";

    // The model's ranking above answers "who is next". This list answers "where
    // did the value go", in value order. Printing a second percentage beside the
    // model's score made two different scales look comparable, so this one shows
    // no score and no rank badge, and says what it is.
    const note = document.createElement("p");
    note.className = "dispersal-note";
    note.textContent =
      "Where the value went, nearest first: what each wallet received or routed, how many hops from the traced wallet, and whether it touches an exchange or a bridge. This is a structural list, not a risk ranking, and it does not sum across assets." +
      combinedClause(state.candidatesCombined);
    candidateContainer.append(note);

    const mergedCandidates = mergeCandidates(report.ranked_dispersal_candidates);
    state.candidatesCombined = mergedCandidates.combined;
    mergedCandidates.rows.forEach((cand) => {
      const card = document.createElement("div");
      card.className = `candidate-card ${cand.is_exchange ? "exchange" : ""}`;
      card.innerHTML = `
        <div class="candidate-info">
          <div class="candidate-addr">${formatAddress(cand.address)}</div>
          ${cand.entity ? `<div class="candidate-entity" title="${escapeHtml(entityTitle(cand.entity))}">${escapeHtml(entitySummary(cand.entity))}</div>` : ""}
          <div class="candidate-justification">${escapeHtml(cand.justification)}</div>
          ${cand.partial ? `<div class="finding-partial">${partialNote(cand.partial_note)}</div>` : ""}
        </div>
      `;

      card.addEventListener("click", () => {
        state.selectedCandidate = cand.address;
        highlightAndCenterNode(cand.address);
      });

      candidateContainer.append(card);
    });

    reportPanel.append(candidateContainer);
  }

  reportPanel.append(highlights, actions);

  // Where a freeze request is addressed from, or why there is none. A letter
  // needs a named exchange; a wallet that only looks like one is a gap to say
  // out loud, not a compliance team to write to.
  if (exchangeRegistry.loaded) {
    const { exchanges, unnamed } = exchangeTouchpoints(payload);
    const freeze = document.createElement("p");
    freeze.className = "freeze-line";
    if (exchanges.length) {
      // Name it. "1 exchange received funds" tells a reader that a letter could be
      // sent without telling them who to send it to, and the payload carries the
      // name, the source and the date it was read.
      const named = exchanges.filter((entry) => entry.entity);
      const names = named
        .slice(0, 3)
        // The label is the specific wallet ("Binance 14"), the name is the entity
        // ("Binance"). A freeze letter is addressed to the wallet, so the specific
        // one is what a reader needs.
        .map((entry) =>
          entitySummary({
            ...entry.entity,
            name: entry.entity.label || entry.entity.name,
            kind: entry.entity.kind || "exchange",
          }),
        )
        .join("; ");
      const more = named.length > 3 ? ` and ${named.length - 3} more` : "";
      freeze.textContent = names
        ? `${countText(exchanges.length, "exchange")} received funds in this trace: ${names}${more}. Export the freeze request letter from the Export menu above.`
        : `${countText(exchanges.length, "exchange")} received funds in this trace. Export the freeze request letter from the Export menu above.`;
    } else {
      // The product does produce a freeze request; this trace has nowhere to
      // address one. Saying "there is no freeze request" told a reader the
      // feature does not exist, when what is missing is a touchpoint.
      // The recommended action below already offers the case-with-a-touchpoint,
      // so the paragraph states the fact and leaves the offer to the one place
      // that is an action. Two copies of the same sentence on one screen read as
      // a page that is padding.
      freeze.textContent =
        "No exchange or custodian wallet was identified in this trace, so a freeze request has nowhere to go.";
    }
    if (unnamed.length) {
      freeze.textContent += ` ${countText(unnamed.length, "wallet")} ${agreeText(unnamed.length, "looks", "look")} like an exchange or custodian but ${agreeText(unnamed.length, "is", "are")} not in our list, so no letter is addressed to ${agreeText(unnamed.length, "it", "them")}.`;
    }
    reportPanel.append(freeze);
  }

  // The caveats sit at the end of the card, after the findings and the actions,
  // so they never push a real finding down the page. They are a plain list
  // rather than a warning banner: on most cases one or two of them are true, and
  // a case with nothing to declare still says what was checked.
  const provenance = provenanceLines(payload);
  if (provenance.length) {
    const block = document.createElement("div");
    block.className = "provenance";
    const heading = document.createElement("strong");
    heading.textContent = "What this trace does not prove";
    block.append(heading);
    provenance.forEach((line) => {
      const item = document.createElement("p");
      item.textContent = line;
      block.append(item);
    });
    reportPanel.append(block);
  }
}

function renderStats(payload) {
  const metadata = payload.metadata || {};
  const stats = [
    ["Node", "Nodes", metadata.graph_node_count || 0],
    ["Link", "Links", metadata.graph_link_count || 0],
    ["Log", "Logs", metadata.raw_log_count || 0],
    ["Finding", "Findings", (payload.anomalies || []).length],
  ];
  // "1 FINDINGS" above the graph is the first number a reader sees, and the
  // label is set in small capitals so the mistake is not hidden by prose.
  statsGrid.replaceChildren(...stats.map(([one, many, value]) => {
    const item = document.createElement("div");
    const strong = document.createElement("strong");
    const span = document.createElement("span");
    strong.textContent = Number(value).toLocaleString();
    span.textContent = Number(value) === 1 ? one : many;
    item.append(strong, span);
    return item;
  }));
}

function renderFindings(findings, outcomes = []) {
  const unique = dedupeFindings(findings);
  const declined = (outcomes || []).filter((outcome) => !outcome.findings && outcome.note);

  if (!unique.length) {
    anomalyList.className = "finding-list muted";
    // An empty panel that looks the same as a clean case is the worst output
    // this tool can give, so say what each rule saw and why it declined.
    if (!declined.length) {
      anomalyList.textContent = "None";
      return;
    }
    anomalyList.replaceChildren(declinedRules(declined));
    return;
  }

  anomalyList.className = "finding-list";
  const items = unique.map(findingItem);
  // The rules that ran and declined are most useful on a case that found
  // something: they say what else was nearly there, and what would have been
  // reported under a different window. They sit below the findings and quieter,
  // so a real finding still leads.
  if (declined.length) {
    items.push(declinedRules(declined));
  }
  anomalyList.replaceChildren(...items);
}

function findingItem(finding) {
  const item = document.createElement("article");
  item.className = `finding ${finding.severity}`;
  const title = document.createElement("strong");
  const wallet = finding.node ? ` - ${shortAddress(finding.node)}` : "";
  title.textContent = `${titleCase(finding.type)} - ${finding.severity}${wallet}`;
  const description = document.createElement("div");
  description.textContent = finding.description;
  const path = document.createElement("code");
  path.textContent = finding.path?.length ? finding.path.join(" -> ") : finding.node || "";
  item.append(title, description, path);
  if (finding.partial) {
    const partial = document.createElement("div");
    partial.className = "finding-partial";
    // Same tag, same place, on the finding and on the value card: the page
    // teaches one signal for "this total came from a cut list", so a reader who
    // learns it on a finding reads it on the card without being told again.
    partial.innerHTML = partialNote(finding.partial_note);
    item.append(partial);
  }
  return item;
}

/** The rules that ran and produced nothing, with the condition that stopped them. */
function declinedRules(declined) {
  const section = document.createElement("section");
  section.className = "declined-rules";
  const heading = document.createElement("h3");
  heading.textContent = "Also checked, no finding";
  section.append(heading);
  declined.forEach((outcome) => {
    const item = document.createElement("article");
    item.className = "declined-rule";
    const title = document.createElement("strong");
    title.textContent = titleCase(outcome.rule);
    const why = document.createElement("div");
    why.textContent = outcome.note;
    item.append(title, why);
    section.append(item);
  });
  return section;
}

function renderWarnings(warnings) {
  if (!warnings.length) {
    warningList.className = "finding-list muted";
    warningList.textContent = "None";
    return;
  }
  warningList.className = "finding-list";
  warningList.replaceChildren(...warnings.map((warning) => {
    const item = document.createElement("article");
    item.className = "finding low";
    item.textContent = warning;
    return item;
  }));
}

/* ------------------------------------------------------------------ graph
 *
 * The payload arrives as a bipartite chain: wallet -> transaction -> wallet.
 * Drawn literally that is a row of spokes, two nodes and two edges for every
 * transfer. buildFlowGraph() folds each transaction into a single
 * wallet-to-wallet edge that keeps its value, its transfer count and its
 * transaction hashes, so the picture reads as money moving between wallets.
 *
 * What gets drawn, and how, follows four rules:
 *   - only the root, the exit hop, wallets carrying a rule finding and the
 *     top five ranked wallets carry a label by default; the rest label on
 *     hover or when selected;
 *   - edge width and opacity track the value moved, and the path curves so
 *     direction reads before the legend does;
 *   - node radius tracks value, fill tracks role, and the rust accent belongs
 *     to the exit hop alone;
 *   - the view opens on the root and its immediate neighbours; clicking a
 *     wallet opens its neighbours too.
 */

function graphMeta(payload) {
  const metadata = payload.metadata || {};
  const root = String(metadata.target || "").toLowerCase();
  const exit = payload.ml_risk?.exit_hop?.address ? String(payload.ml_risk.exit_hop.address).toLowerCase() : null;
  const rankedIndex = new Map();
  (payload.ml_risk?.ranking || []).slice(0, 5).forEach((row, index) => {
    rankedIndex.set(String(row.address || "").toLowerCase(), index + 1);
  });
  const findingWallets = new Set();
  dedupeFindings(payload.anomalies || []).forEach((finding) => {
    if (finding.node) findingWallets.add(String(finding.node).toLowerCase());
  });
  return { root, exit, rankedIndex, findingWallets };
}

function buildFlowGraph(payload) {
  const meta = graphMeta(payload);
  const rawNodes = payload.nodes || [];
  const wallets = new Map();

  rawNodes.forEach((node) => {
    if (node.kind === "transaction") return;
    const id = String(node.id).toLowerCase();
    wallets.set(id, {
      ...node,
      id,
      rawId: node.id,
      flow: Math.abs(Number(node.total_in) || 0) + Math.abs(Number(node.total_out) || 0),
    });
  });

  const edges = new Map();
  const inbound = new Map();
  const outbound = new Map();

  const addEdge = (from, to, value, link) => {
    if (!wallets.has(from) || !wallets.has(to) || from === to) return;
    const key = `${from}|${to}`;
    const amount = Math.abs(Number(value) || 0);
    const existing = edges.get(key);
    if (existing) {
      existing.value += amount;
      existing.count += 1;
      if (link?.tx_hash) existing.txHashes.push(link.tx_hash);
      return;
    }
    edges.set(key, {
      source: from,
      target: to,
      value: amount,
      count: 1,
      txHashes: link?.tx_hash ? [link.tx_hash] : [],
      token: link?.token || "",
      // The contract travels with the token because the symbol may not exist:
      // an unresolved token arrives as a placeholder, and a label that says
      // "0.24975 token" names nothing a reader can look up. The contract is the
      // one identifier that is always real.
      contract_address: link?.contract_address || "",
      asset_standard: link?.asset_standard || "",
    });
  };

  (payload.links || []).forEach((link) => {
    const source = rawNodes[link.source];
    const target = rawNodes[link.target];
    if (!source || !target) return;
    const sourceIsTx = source.kind === "transaction";
    const targetIsTx = target.kind === "transaction";
    if (targetIsTx && !sourceIsTx) {
      // A transaction can have several legs: one payment splitting between two
      // wallets, or several senders feeding one. Keeping only the last leg left
      // every other wallet in that transaction drawn with no line, which reads
      // as a broken graph rather than a partial one.
      const legs = inbound.get(target.id) || [];
      legs.push({ wallet: String(source.id).toLowerCase(), link });
      inbound.set(target.id, legs);
    } else if (sourceIsTx && !targetIsTx) {
      const legs = outbound.get(source.id) || [];
      legs.push({ wallet: String(target.id).toLowerCase(), link });
      outbound.set(source.id, legs);
    } else if (!sourceIsTx && !targetIsTx) {
      addEdge(String(source.id).toLowerCase(), String(target.id).toLowerCase(), link.value, link);
    }
  });

  inbound.forEach((entries, txId) => {
    const outs = outbound.get(txId) || [];
    entries.forEach((entry) => {
      outs.forEach((out) => {
        addEdge(entry.wallet, out.wallet, out.link.value ?? entry.link.value, out.link);
      });
    });
  });

  const adjacency = new Map();
  edges.forEach((edge) => {
    if (!adjacency.has(edge.source)) adjacency.set(edge.source, new Set());
    if (!adjacency.has(edge.target)) adjacency.set(edge.target, new Set());
    adjacency.get(edge.source).add(edge.target);
    adjacency.get(edge.target).add(edge.source);
  });

  const hops = new Map();
  const parents = new Map();
  if (wallets.has(meta.root)) {
    hops.set(meta.root, 0);
    const queue = [meta.root];
    while (queue.length) {
      const current = queue.shift();
      const next = hops.get(current) + 1;
      (adjacency.get(current) || []).forEach((neighbour) => {
        if (hops.has(neighbour)) return;
        hops.set(neighbour, next);
        parents.set(neighbour, current);
        queue.push(neighbour);
      });
    }
  }
  const unreached = (d3.max(Array.from(hops.values())) ?? 0) + 1;

  const nodes = Array.from(wallets.values()).map((node) => ({
    ...node,
    hops: hops.has(node.id) ? hops.get(node.id) : unreached,
    isRoot: node.id === meta.root,
    isExit: Boolean(meta.exit) && node.id === meta.exit,
    isFinding: meta.findingWallets.has(node.id),
    rank: meta.rankedIndex.get(node.id) || null,
  }));

  return {
    nodes,
    edges: Array.from(edges.values()),
    byId: new Map(nodes.map((node) => [node.id, node])),
    adjacency,
    parents,
    meta,
    payload,
  };
}

function visibleWalletIds(graph) {
  if (!graph) return new Set();
  const visible = new Set();
  graph.nodes.forEach((node) => {
    if (node.hops <= state.focusDepth) visible.add(node.id);
  });
  // A finding or a ranked wallet is the reason to look at the graph, so it is
  // always shown, together with the path that reaches it from the root.
  graph.nodes.forEach((node) => {
    if (!node.isFinding && !node.rank && !node.isExit) return;
    let cursor = node.id;
    let guard = 0;
    while (cursor && !visible.has(cursor) && guard < 40) {
      visible.add(cursor);
      cursor = graph.parents.get(cursor);
      guard += 1;
    }
  });
  state.expanded.forEach((id) => {
    if (!graph.byId.has(id)) return;
    visible.add(id);
    (graph.adjacency.get(id) || []).forEach((neighbour) => visible.add(neighbour));
  });
  state.pinned.forEach((id) => {
    if (graph.byId.has(id)) visible.add(id);
  });
  if (state.selected && graph.byId.has(state.selected)) visible.add(state.selected);
  return visible;
}

function isVenueNode(node) {
  return (
    node.role === "exchange_candidate" ||
    node.role === "bridge_candidate" ||
    node.tags?.includes("exchange_candidate") ||
    node.tags?.includes("bridge_candidate")
  );
}

function nodeRoleClass(node) {
  if (node.isBucket) return "role-bucket";
  if (node.isExit) return "role-exit";
  if (node.isRoot) return "role-root";
  if (node.isFinding) return "role-finding";
  if (isVenueNode(node)) return "role-venue";
  return "role-plain";
}

function labelsByDefault(node) {
  // Every drawn node carries its label. A value that exists only in a hover is
  // a value a phone never sees, and a picture nobody hovers during a skim says
  // nothing - which is what the audit found: no numbers on the canvas at all.
  return true;
}

function tokenLabelPlain(symbol, contract, assetStandard) {
  const value = String(symbol || "").trim();
  if (value && !looksPlaceholderToken(value)) return value;
  // An unresolved token has no name to print. "0.24975 token" is the same word
  // on every amount: it costs the width of a word and names nothing a reader can
  // look up, and on this canvas the width is what decides whether the label fits
  // at all. The amount is the fact; the token is named once, where the trace
  // says which token it followed, and the contract is on the hover card. So the
  // canvas prints the number alone rather than a placeholder word.
  const address = String(contract || "").trim();
  if (address) return "";
  if (String(assetStandard || "").toUpperCase() === "NATIVE") return "native";
  return "token";
}

function edgeAmountText(edge) {
  const amount = Number(edge.amount ?? edge.value ?? 0);
  if (!amount) return "";
  const label = tokenLabelPlain(edge.token, edge.contract_address, edge.asset_standard);
  return label ? `${formatAmount(amount)} ${label}` : formatAmount(amount);
}

// The default view drew roles and scores and no money at all, so the one number
// a complainant asks about first - how much moved - existed only on hover, which
// a phone never sees. The largest transfers carry their amount on the canvas;
// the rest stay on hover, because a label on every edge is unreadable at this
// density.
function labelledEdges(edges, limit = 6) {
  const ranked = edges
    .filter((edge) => Number(edge.amount ?? edge.value ?? 0) > 0)
    .sort((a, b) => Number(b.amount ?? b.value ?? 0) - Number(a.amount ?? a.value ?? 0));
  return new Set(ranked.slice(0, limit).map((edge) => `${edge.source}|${edge.target}`));
}

// The canvas is not the place for the classifier's full vocabulary: "Swap
// Router Candidate" is 21 characters of label running across whatever sits
// beside the wallet. The short form is the word a reader uses out loud.
function shortRole(role) {
  const map = {
    swap_router_candidate: "Router",
    liquidity_pool_candidate: "Pool",
    collector_wallet: "Collector",
    dispersal_hub: "Dispersal hub",
    exchange_candidate: "Exchange",
    bridge_candidate: "Bridge",
  };
  return map[String(role)] || titleCase(String(role));
}

function nodeLabelText(node) {
  if (node.isBucket) return `${node.memberCount} wallets`;
  const address = shortAddress(node.rawId || node.id);
  // A narrow canvas cannot fit the address, the role and the percentage, and
  // dropping the whole label silently loses a wallet from the picture. The short
  // form keeps every wallet named: who it is, without what it was labelled.
  if (typeof chart !== "undefined" && chart && chart.clientWidth && chart.clientWidth < 380) {
    if (node.isExit) return `exit hop \u00b7 ${address}`;
    if (node.isRoot) return `root \u00b7 ${address}`;
    if (node.rank) return `#${node.rank} ${address}`;
    return address;
  }
  // The role and the score are already computed for the tooltip; drawing them
  // is text on geometry that is already there.
  const role = node.role ? ` \u00b7 ${shortRole(node.role)}` : "";
  const risk = node.risk_score ? ` \u00b7 ${Math.round(node.risk_score * 100)}%` : "";
  if (node.isExit) return `exit hop \u00b7 ${address}${role}${risk}`;
  if (node.isRoot) return `root \u00b7 ${address}${role}${risk}`;
  if (node.rank) return `#${node.rank} ${address}${role}${risk}`;
  return `${address}${role}${risk}`;
}

function placeDefaultLabels(selection, position) {
  // Root, exit hop and the top-ranked wallet are the three annotations the
  // canvas cannot do without: they are placed first and are never dropped,
  // they only move to a free offset. Everything else is dropped rather than
  // drawn over a label or a wallet.
  const order = (node) => {
    if (node.isRoot) return 0;
    if (node.isExit) return 1;
    if (node.rank) return 1 + node.rank;
    if (node.isFinding) return 10;
    return 20;
  };
  const mandatory = (node) => Boolean(node.isRoot || node.isExit || node.rank === 1);
  const placed = [];
  const discs = Array.from(position.entries());
  // The amount on a band is a label too, and it is drawn before these. A wallet
  // label written across it makes both unreadable, and the band's own text is
  // the number a reader came for.
  const linkLabelBoxes = [];
  const chartNode = typeof chart !== "undefined" && chart ? chart : null;
  if (chartNode && chartNode.querySelectorAll) {
    chartNode.querySelectorAll(".graph-link-label").forEach((element) => {
      try {
        const box = element.getBBox();
        linkLabelBoxes.push({ left: box.x, right: box.x + box.width, top: box.y, bottom: box.y + box.height });
      } catch (error) {
        /* a label that cannot be measured is not worth failing a render over */
      }
    });
  }

  const boxFor = (node, side, offset) => {
    const anchor = position.get(node.id);
    const text = node.labelText || "";
    const width = text.length * 5.7;
    const left = side === "end" ? anchor.x - node.r - 7 - width : anchor.x + node.r + 7;
    return { left, right: left + width, top: anchor.y - 8 + offset, bottom: anchor.y + 7 + offset };
  };
  const frame = chartSize().width;
  const frameHeight = chartSize().height;
  const free = (box, node) =>
    box.left > 2 &&
    box.right < frame - 2 &&
    box.top > 2 &&
    box.bottom < frameHeight - 2 &&
    !placed.some(
      (other) => box.left < other.right && box.right > other.left && box.top < other.bottom && box.bottom > other.top,
    ) &&
    !discs.some(
      ([id, point]) =>
        id !== node.id &&
        box.left < point.x + point.r + 2 &&
        box.right > point.x - point.r - 2 &&
        box.top < point.y + point.r + 2 &&
        box.bottom > point.y - point.r - 2,
    ) &&
    !linkLabelBoxes.some(
      (other) => box.left < other.right + 2 && box.right > other.left - 2 && box.top < other.bottom + 2 && box.bottom > other.top - 2,
    );

  selection
    .filter((node) => labelsByDefault(node))
    .sort((a, b) => order(a) - order(b))
    .each(function (node) {
      const label = d3.select(this).select(".node-label");
      const anchor = position.get(node.id);
      if (!anchor) {
        label.classed("is-shown", false);
        return;
      }
      node.labelText = label.text() || "";
      const sides = anchor.x > chartSize().width - 150 ? ["end", "start"] : ["start", "end"];
      const offsets = [0, -13, 13, -26, 26, -39, 39, -52, 52];
      let chosen = null;
      for (const side of sides) {
        for (const offset of offsets) {
          const box = boxFor(node, side, offset);
          if (free(box, node)) {
            chosen = { side, offset, box };
            break;
          }
        }
        if (chosen) break;
      }
      if (!chosen && mandatory(node)) {
        // A label that matters is kept even when every offset is taken, but it
        // is kept inside the frame: running off the bottom edge loses the words
        // entirely, which is worse than an overlap the reader can still read
        // past. Offsets are tried in order and the first that fits vertically
        // wins; if none does, the label is pulled up to the bottom edge.
        let best = null;
        for (const side of sides) {
          for (const offset of offsets) {
            const box = boxFor(node, side, offset);
            const inside = box.left > 2 && box.right < frame - 2 && box.top > 2 && box.bottom < frameHeight - 2;
            if (inside) {
              best = { side, offset, box };
              break;
            }
            if (best === null) best = { side, offset, box };
          }
          if (best && best.box.top > 2 && best.box.bottom < frameHeight - 2) break;
        }
        chosen = best || { side: sides[0], offset: 0, box: boxFor(node, sides[0], 0) };
        const anchorY = anchor.y;
        const maxOffset = frameHeight - 4 - (anchorY + 7);
        const minOffset = 4 - (anchorY - 8);
        chosen.offset = Math.min(Math.max(chosen.offset, minOffset), maxOffset);
        chosen.box = boxFor(node, chosen.side, chosen.offset);
      }
      if (!chosen) {
        label.classed("is-shown", false);
        return;
      }
      label
        .attr("text-anchor", chosen.side)
        .attr("x", (item) => {
          const point = position.get(item.id);
          return chosen.side === "end" ? -(item.r + 7) : item.r + 7;
        })
        .attr("y", 3.5 + chosen.offset);
      placed.push(chosen.box);
      label.classed("is-shown", true);
    });
}

function prefersReducedMotion() {
  return Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
}

/**
 * What the numbers on the canvas are denominated in.
 *
 * The canvas prints amounts with no suffix, so the page has to say the unit
 * somewhere, and it has to be the same words in all three places that mention it:
 * under the canvas, in the trail sentence, and in the value rows. A token whose
 * symbol did not resolve arrives as a TKN- placeholder, which is a debugging
 * handle rather than a name, so the contract is what makes it identifiable.
 */
function amountUnitName(payload) {
  const served = String(payload?.metadata?.amount_unit_name || "").trim();
  if (served) {
    let contract = "";
    for (const link of payload?.links || []) {
      if (link.contract_address) {
        contract = String(link.contract_address);
        break;
      }
    }
    return { name: contract ? `${served} (${shortAddress(contract)})` : served, explained: false };
  }
  const symbol = String(payload?.trail?.token_symbol || payload?.conservation?.token_symbol || "").trim();
  let contract = "";
  for (const link of payload?.links || []) {
    if (String(link.token || "").toLowerCase() === symbol.toLowerCase() && link.contract_address) {
      contract = String(link.contract_address);
      break;
    }
  }
  const named = Boolean(symbol) && !looksPlaceholderToken(symbol);
  if (named) {
    return { name: contract ? `${symbol} (${shortAddress(contract)})` : symbol, explained: false };
  }
  if (!symbol && !contract) return { name: "", explained: false };
  return {
    name: `${symbol || "the token in this case"}${contract ? ` (${shortAddress(contract)})` : ""}`,
    explained: true,
  };
}

function renderChartUnit(payload) {
  const line = document.querySelector("#chart-unit");
  if (!line) return;
  const unit = amountUnitName(payload);
  // The server composes this sentence, because it is the one place that knows what
  // the contract calls itself. The fallback covers a payload from an older build.
  const fromServer = String(payload?.metadata?.amount_unit_line || "").trim();
  // The server's line is shown even when the client could resolve no name. A case
  // whose tokens all answer with no symbol has nothing to name, and the server's
  // sentence is the only one that can say so: hiding it on the empty name left the
  // caption silent on exactly the case that needed explaining.
  if (!unit.name && !fromServer) {
    line.hidden = true;
    line.textContent = "";
    return;
  }
  line.hidden = false;
  line.textContent = fromServer
    || (unit.explained ? `Amounts are in ${unit.name}, a token with no public symbol.` : `Amounts are in ${unit.name}.`);
}

function renderChart(rawPayload, options = {}) {
  renderChartUnit(rawPayload);
  // The tooltip names the token the same way the caption does.
  state.amountUnitName = amountUnitName(rawPayload).name || "";
  if (!rawPayload?.nodes?.length || !rawPayload?.links?.length) {
    chart.className = "chart empty-state";
    chart.style.height = "";
    chart.style.minHeight = "";
    chart.textContent = "No transfer flow found";
    hideGraphPopup();
    return;
  }

  const graph = buildFlowGraph(rawPayload);
  state.graph = graph;
  const visible = visibleWalletIds(graph);
  const animate = options.animate !== false && !prefersReducedMotion();

  if (state.mode === "node-link") {
    renderNodeLink(graph, visible, animate);
  } else {
    renderSankey(graph, visible, animate);
  }

  renderLegendOverlay();
  renderGraphBanner(rawPayload);
}

function flowRows(nodes, width) {
  const acrossSpan = Math.max(140, width - 34 - 86);
  const widest = d3.max(d3.rollup(nodes, (group) => group.length, (node) => node.hops).values()) || 1;
  const cap = Math.max(4, Math.min(12, (acrossSpan / widest) * 0.42));
  const perRow = Math.max(1, Math.floor(acrossSpan / (2 * cap + 14)));
  const rows = [];
  Array.from(d3.group(nodes, (node) => node.hops).keys())
    .sort((a, b) => a - b)
    .forEach((hop) => {
      const group = nodes.filter((node) => node.hops === hop);
      for (let index = 0; index < group.length; index += perRow) {
        rows.push(group.slice(index, index + perRow));
      }
    });
  return { rows: rows.length, cap };
}

function fitChartHeight(nodes, width) {
  const { rows, cap } = flowRows(nodes, width);
  const wanted = 30 + Math.max(0, rows - 1) * (2 * cap + 34) + 26;
  const height = Math.max(width < 560 ? 260 : 340, Math.min(wanted, 660));
  chart.style.height = `${Math.round(height)}px`;
  chart.style.minHeight = "0px";
}

function layoutFlow(nodes, width, height) {
  // The graph column stays narrow even on a wide screen, so the flow runs top
  // to bottom: the root sits at the top and every hop moves one band down.
  const pad = { top: 30, right: 86, bottom: 26, left: 34 };
  const acrossSpan = Math.max(140, width - pad.left - pad.right);
  const alongSpan = Math.max(120, height - pad.top - pad.bottom);
  const maxFlow = d3.max(nodes, (node) => node.flow) || 1;
  const lanes = Array.from(new Set(nodes.map((node) => node.hops))).sort((a, b) => a - b);
  const grouped = lanes.map((hop) =>
    nodes.filter((node) => node.hops === hop).sort((a, b) => b.flow - a.flow),
  );

  // A busy band wraps into sub-rows, and the radius cap keeps the dots apart.
  const widest = d3.max(grouped, (group) => group.length) || 1;
  const cap = Math.max(3.5, Math.min(12, (acrossSpan / widest) * 0.42));
  const radius = d3.scaleSqrt().domain([0, maxFlow]).range([3, cap]);
  const perRow = Math.max(1, Math.floor(acrossSpan / (2 * cap + 14)));

  const rows = [];
  grouped.forEach((group) => {
    for (let index = 0; index < group.length; index += perRow) {
      rows.push(group.slice(index, index + perRow));
    }
  });

  const position = new Map();
  const rowSpan = rows.length > 1 ? alongSpan / (rows.length - 1) : 0;
  rows.forEach((row, rowIndex) => {
    const y = rows.length > 1 ? pad.top + rowIndex * rowSpan : pad.top + alongSpan / 2;
    row.forEach((node, index) => {
      const r = radius(node.flow);
      node.r = r;
      const x = pad.left + (acrossSpan * (index + 0.5)) / row.length;
      position.set(node.id, { x, y, r });
    });
  });

  return { position, rows: rows.length };
}

function linkPath(source, target) {
  if (!source || !target) return "";
  const dx = target.x - source.x;
  const dy = target.y - source.y;
  const length = Math.hypot(dx, dy) || 1;
  const ux = dx / length;
  const uy = dy / length;
  const x1 = source.x + ux * (source.r + 2);
  const y1 = source.y + uy * (source.r + 2);
  const x2 = target.x - ux * (target.r + 3);
  const y2 = target.y - uy * (target.r + 3);
  if (Math.abs(y2 - y1) < 8) {
    // Two wallets on the same band: bow the edge so it does not hide the row.
    const bow = Math.max(26, Math.abs(x2 - x1) * 0.32);
    return `M${x1},${y1} C${x1},${y1 + bow} ${x2},${y2 + bow} ${x2},${y2}`;
  }
  const mid = (y1 + y2) / 2;
  return `M${x1},${y1} C${x1},${mid} ${x2},${mid} ${x2},${y2}`;
}

function addFlowMarker(svg) {
  svg
    .append("defs")
    .append("marker")
    .attr("id", "flow-arrow")
    .attr("viewBox", "0 -3 6 6")
    .attr("refX", 5.5)
    .attr("refY", 0)
    .attr("markerWidth", 3.2)
    .attr("markerHeight", 3.2)
    .attr("markerUnits", "userSpaceOnUse")
    .attr("orient", "auto")
    .append("path")
    .attr("class", "flow-arrow")
    .attr("d", "M0,-2.2 L4,0 L0,2.2 Z");
}

function renderNodeLink(graph, visible, animate) {
  state.sankeySummary = null;
  const visibleNodes = graph.nodes.filter((node) => visible.has(node.id));
  // What this view draws, for the banner: the case has 78 links, this canvas has
  // the ones whose two ends are both on it, and a sentence that mixes the two
  // claims a picture the reader is not looking at.
  state.drawnView = {
    mode: "node-link",
    wallets: visibleNodes.length,
    links: graph.edges.filter((edge) => visible.has(edge.source) && visible.has(edge.target)).length,
  };
  fitChartHeight(visibleNodes, Math.max(320, Math.floor(chart.getBoundingClientRect().width || 640)));
  const { width, height } = chartSize();
  const { svg, viewport } = resetSvg(width, height);
  addFlowMarker(svg);

  const nodes = graph.nodes.filter((node) => visible.has(node.id));
  const edges = graph.edges.filter((edge) => visible.has(edge.source) && visible.has(edge.target));
  const layout = layoutFlow(nodes, width, height);
  const position = layout.position;
  state.positions = position;

  const maxValue = d3.max(edges, (edge) => edge.value) || 1;
  // Every drawn line has a floor. At 0.7px and 13% opacity a small transfer was
  // invisible on the dark background, so a wallet whose only edge was small read
  // as a node floating at the bottom with nothing attached to it - which looks
  // like a broken graph, not like a small amount.
  const widthScale = d3.scaleSqrt().domain([0, maxValue]).range([1.2, 6]);
  const opacityScale = d3.scaleSqrt().domain([0, maxValue]).range([0.38, 0.85]);

  const link = viewport
    .append("g")
    .attr("class", "graph-links")
    .selectAll("path")
    .data(edges, (edge) => `${edge.source}|${edge.target}`)
    .join("path")
    .attr("class", "graph-link")
    .attr("stroke-width", (edge) => widthScale(edge.value))
    .attr("stroke-opacity", (edge) => opacityScale(edge.value))
    .attr("marker-end", "url(#flow-arrow)")
    .attr("d", (edge) => linkPath(position.get(edge.source), position.get(edge.target)));

  link.append("title").text(linkTooltip);

  const labelled = labelledEdges(edges);
  const labelledEdgesList = edges.filter((edge) => labelled.has(`${edge.source}|${edge.target}`));
  // Where along its own line each label sits. Two transfers between the same
  // two rows used to land on the same midpoint and print over each other.
  const stagger = [0.5, 0.64, 0.36, 0.76, 0.24, 0.88];
  const fractions = new Map();
  const bySource = d3.group(labelledEdgesList, (edge) => edge.source);
  bySource.forEach((group) => {
    group
      .slice()
      .sort((a, b) => Number(b.amount ?? b.value ?? 0) - Number(a.amount ?? a.value ?? 0))
      .forEach((edge, index) => {
        fractions.set(`${edge.source}|${edge.target}`, stagger[index % stagger.length]);
      });
  });
  // Largest amount first: when two labels compete for the same space, the one a
  // reader most needs is the one that keeps its place.
  const labelOrder = [...labelledEdgesList].sort(
    (a, b) => Number(b.amount ?? b.value ?? 0) - Number(a.amount ?? a.value ?? 0),
  );
  const edgeAmounts = viewport
    .append("g")
    .attr("class", "graph-edge-amounts")
    .selectAll("text")
    .data(labelOrder)
    .join("text")
    .attr("class", "graph-edge-amount")
    .attr("text-anchor", "middle")
    .attr("x", (edge) => {
      const from = position.get(edge.source);
      const to = position.get(edge.target);
      const f = fractions.get(`${edge.source}|${edge.target}`) ?? 0.5;
      return from.x + (to.x - from.x) * f;
    })
    .attr("y", (edge) => {
      const from = position.get(edge.source);
      const to = position.get(edge.target);
      const f = fractions.get(`${edge.source}|${edge.target}`) ?? 0.5;
      return from.y + (to.y - from.y) * f - 4;
    })
    .text(edgeAmountText);
  // Where this label can move if it collides: off its own line, not off the graph.
  edgeAmounts.each(function (edge) {
    const from = position.get(edge.source);
    const to = position.get(edge.target);
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const length = Math.hypot(dx, dy) || 1;
    this.__perp = { x: -dy / length, y: dx / length };
    this.__along = { x: dx, y: dy };
    this.__base = { x: Number(this.getAttribute("x")), y: Number(this.getAttribute("y")) };
  });
  placeLinkLabels(edgeAmounts);


  const node = viewport
    .append("g")
    .attr("class", "graph-nodes")
    .selectAll("g")
    .data(nodes, (item) => item.id)
    .join("g")
    .attr("class", (item) => `node-group ${nodeRoleClass(item)}${item.id === state.selected ? " is-selected" : ""}`)
    .attr("transform", (item) => {
      const point = position.get(item.id);
      return `translate(${point.x},${point.y})`;
    });

  node
    .append("circle")
    .attr("class", "node-dot")
    .attr("r", (item) => item.r)
    .attr("stroke-width", (item) => (item.isRoot ? 2 : 1.1));

  node
    .append("text")
    .attr("class", (item) => `node-label${labelsByDefault(item) ? " is-shown" : ""}`)
    .attr("x", (item) => {
      const point = position.get(item.id);
      return point.x > width - 148 ? -(item.r + 7) : item.r + 7;
    })
    .attr("y", 3.5)
    .attr("text-anchor", (item) => (position.get(item.id).x > width - 148 ? "end" : "start"))
    .text(nodeLabelText);

  node.append("title").text(nodeTooltip);
  placeDefaultLabels(node, position);

  node.call(
    d3
      .drag()
      .on("start", (event, item) => {
        item.dragging = true;
      })
      .on("drag", (event, item) => {
        const point = position.get(item.id);
        point.x = event.x;
        point.y = event.y;
        d3.select(event.sourceEvent.target.parentNode).attr("transform", `translate(${point.x},${point.y})`);
        link.attr("d", (edge) => linkPath(position.get(edge.source), position.get(edge.target)));
      })
      .on("end", (event, item) => {
        item.dragging = false;
      }),
  );

  node.on("click", (event, item) => {
    event.stopPropagation();
    toggleWalletFocus(item.id);
  });

  bindNodeInteractions(node, graph.payload);

  if (animate) {
    link
      .attr("stroke-dasharray", function () {
        const length = this.getTotalLength();
        return `${length} ${length}`;
      })
      .attr("stroke-dashoffset", function () {
        return this.getTotalLength();
      })
      .transition()
      .duration(520)
      .ease(d3.easeCubicOut)
      .attr("stroke-dashoffset", 0)
      .on("end", function () {
        d3.select(this).attr("stroke-dasharray", null);
      });

    node
      .select(".node-dot")
      .attr("r", 0)
      .transition()
      .duration(420)
      .ease(d3.easeCubicOut)
      .attr("r", (item) => item.r);
  }
}

// A Sankey only carries flow that moves downstream, so this view draws the
// root's forward flow and groups the tail of every layer into one labelled
// bucket. Two things make a real case unreadable otherwise: a wallet that only
// receives a few hundred dust deposits (a fan-in the Sankey cannot draw, which
// also stretched one node to the full height of the chart) and a layer of 400
// wallets that each drew a one-pixel bar. The budget keeps the busiest layer
// at nine drawn wallets plus a bucket that says how many wallets it stands for.
const SANKEY_LAYER_BUDGET = 9;
const SANKEY_BUCKET_PREFIX = "group:";
// A traced case spans five orders of magnitude: 3 USDT of dust next to a hub
// that moves half a million in the same window. A linear band makes every
// small flow invisible, so the drawing uses the square root of the value and
// every tooltip keeps the exact amount. The legend says so.
function sankeyScale(value) {
  return Math.sqrt(Math.max(0, Number(value) || 0));
}

function sankeyView(graph, visible) {
  const forward = [];
  graph.edges.forEach((edge) => {
    const from = graph.byId.get(edge.source);
    const to = graph.byId.get(edge.target);
    if (!from || !to || !visible.has(from.id) || !visible.has(to.id)) return;
    if (to.hops === from.hops + 1) forward.push({ edge, from, to });
  });

  const inflow = new Map();
  const outflow = new Map();
  forward.forEach(({ edge, from, to }) => {
    inflow.set(to.id, (inflow.get(to.id) || 0) + edge.value);
    outflow.set(from.id, (outflow.get(from.id) || 0) + edge.value);
  });
  const weight = (id) => Math.max(inflow.get(id) || 0, outflow.get(id) || 0);

  const inDag = new Set();
  forward.forEach(({ from, to }) => {
    inDag.add(from.id);
    inDag.add(to.id);
  });

  // The root, the exit hop, the rule findings and the top-ranked wallets are
  // the reason the graph exists, so they are drawn first together with the
  // path that reaches them; the rest of each layer is filled by value moved.
  const keep = new Set();
  const rootId = graph.meta?.root;
  if (rootId && inDag.has(rootId)) keep.add(rootId);
  const addWithPath = (id) => {
    let cursor = id;
    let guard = 0;
    while (cursor && !keep.has(cursor) && guard < 40) {
      keep.add(cursor);
      cursor = graph.parents.get(cursor);
      guard += 1;
    }
  };
  graph.nodes
    .filter((node) => inDag.has(node.id) && (node.isExit || node.isFinding || (node.rank && node.rank <= 5)))
    .forEach((node) => addWithPath(node.id));

  const opened = new Set();
  graph.nodes.forEach((node) => {
    if (!inDag.has(node.id)) return;
    if (!state.expanded.has(node.id) && state.selected !== node.id) return;
    opened.add(node.id);
    (graph.adjacency.get(node.id) || []).forEach((neighbour) => opened.add(neighbour));
  });
  graph.nodes.filter((node) => opened.has(node.id) && inDag.has(node.id)).forEach((node) => addWithPath(node.id));

  const layers = d3.group(graph.nodes.filter((node) => inDag.has(node.id)), (node) => node.hops);
  Array.from(layers.keys())
    .sort((a, b) => a - b)
    .forEach((hop) => {
      const ranked = layers
        .get(hop)
        .slice()
        .sort((a, b) => Number(opened.has(b.id)) - Number(opened.has(a.id)) || weight(b.id) - weight(a.id));
      let drawn = ranked.filter((node) => keep.has(node.id)).length;
      for (const node of ranked) {
        if (drawn >= SANKEY_LAYER_BUDGET) break;
        if (keep.has(node.id)) continue;
        keep.add(node.id);
        drawn += 1;
      }
    });

  const groups = new Map();
  graph.nodes.forEach((node) => {
    if (!inDag.has(node.id) || keep.has(node.id)) return;
    const bucket = groups.get(node.hops) || { hop: node.hops, members: [] };
    bucket.members.push(node);
    groups.set(node.hops, bucket);
  });

  const idFor = (id, hops) => (keep.has(id) ? id : `${SANKEY_BUCKET_PREFIX}${hops}`);

  const linkMap = new Map();
  forward.forEach(({ edge, from, to }) => {
    const sourceId = idFor(from.id, from.hops);
    const targetId = idFor(to.id, to.hops);
    if (sourceId === targetId) return;
    const key = `${sourceId}|${targetId}`;
    const existing = linkMap.get(key);
    if (existing) {
      existing.value += edge.value;
      existing.count += edge.count || 1;
      if (edge.txHashes?.length) existing.txHashes.push(...edge.txHashes);
      return;
    }
    linkMap.set(key, {
      source: sourceId,
      target: targetId,
      value: edge.value,
      amount: edge.value,
      count: edge.count || 1,
      txHashes: edge.txHashes ? [...edge.txHashes] : [],
      token: edge.token || "",
      contract_address: edge.contract_address || "",
      asset_standard: edge.asset_standard || "",
    });
  });
  const links = Array.from(linkMap.values()).map((link) => ({ ...link, value: sankeyScale(link.amount) }));
  const used = new Set();
  links.forEach((link) => {
    used.add(link.source);
    used.add(link.target);
  });

  const nodes = graph.nodes.filter((node) => keep.has(node.id) && used.has(node.id)).map((node) => ({ ...node }));
  groups.forEach((bucket) => {
    const id = `${SANKEY_BUCKET_PREFIX}${bucket.hop}`;
    if (!used.has(id)) return;
    const members = bucket.members.slice().sort((a, b) => weight(b.id) - weight(a.id));
    nodes.push({
      id,
      rawId: id,
      label: `${members.length} wallets`,
      hops: bucket.hop,
      isBucket: true,
      memberCount: members.length,
      members,
      total_in: members.reduce((sum, member) => sum + (Number(member.total_in) || 0), 0),
      total_out: members.reduce((sum, member) => sum + (Number(member.total_out) || 0), 0),
      value: members.reduce((sum, member) => sum + weight(member.id), 0),
      role: null,
      tags: [],
      risk_score: 0,
      isRoot: false,
      isExit: false,
      isFinding: false,
      rank: null,
    });
  });

  // A drawn wallet can still have inbound transfers from wallets that are not
  // drawn: money moving back into the first hop, which a left-to-right Sankey
  // has nowhere to put. It is counted and named on the node rather than lost.
  const drawnIds = new Set(nodes.map((node) => node.id));
  const hiddenIn = new Map();
  graph.edges.forEach((edge) => {
    const from = graph.byId.get(edge.source);
    const to = graph.byId.get(edge.target);
    if (!from || !to || !visible.has(from.id) || !visible.has(to.id)) return;
    if (!drawnIds.has(to.id) || drawnIds.has(from.id)) return;
    const entry = hiddenIn.get(to.id) || { transfers: 0, wallets: new Set() };
    entry.transfers += edge.count || 1;
    entry.wallets.add(from.id);
    hiddenIn.set(to.id, entry);
  });
  nodes.forEach((node) => {
    if (node.isBucket) {
      const top = node.members.slice(0, 3).map((member) => shortAddress(member.rawId || member.id));
      node.sankeyNote = `Grouped: ${node.memberCount} wallets, ${formatAmount(node.value)} moved${
        top.length ? `, largest ${top.join(", ")}` : ""
      }`;
      return;
    }
    const hidden = hiddenIn.get(node.id);
    if (!hidden) return;
    node.sankeyNote = `${hidden.transfers} transfer${hidden.transfers === 1 ? "" : "s"} in from ${hidden.wallets.size} wallet${
      hidden.wallets.size === 1 ? "" : "s"
    } not drawn here (see Node Link)`;
  });

  const undrawn = graph.nodes.filter((node) => visible.has(node.id) && !inDag.has(node.id));
  return {
    nodes,
    links,
    rooted: Boolean(rootId && inDag.has(rootId)),
    drawn: nodes.filter((node) => !node.isBucket).length,
    grouped: nodes.filter((node) => node.isBucket).reduce((sum, node) => sum + node.memberCount, 0),
    undrawn: undrawn.length,
    total: graph.nodes.length,
  };
}

function renderSankey(graph, visible, animate) {
  chart.style.height = "";
  chart.style.minHeight = "";
  const { width, height } = chartSize();
  const view = sankeyView(graph, visible);
  state.sankeySummary = view;
  state.drawnView = { mode: "sankey", wallets: view.nodes.length, links: view.links.length };

  // Without a root in the forward flow there is nothing to lay out left to
  // right, so the node-link view draws the case instead.
  if (!view.rooted || !view.links.length || view.nodes.length < 2) {
    renderNodeLink(graph, visible, animate);
    return;
  }

  const { svg, viewport } = resetSvg(width, height);
  const nodes = view.nodes;
  const index = new Map(nodes.map((node, position) => [node.id, position]));
  const links = view.links.map((link) => ({
    ...link,
    source: index.get(link.source),
    target: index.get(link.target),
    value: Math.max(link.value, 1e-9),
  }));

  let laid;
  try {
    laid = d3
      .sankey()
      .nodeWidth(14)
      .nodePadding(16)
      .nodeSort(null)
      .extent([
        [26, 30],
        [width - 26, height - 26],
      ])({ nodes, links });
  } catch (error) {
    renderNodeLink(graph, visible, animate);
    return;
  }

  const maxValue = d3.max(laid.links, (link) => link.value) || 1;
  const opacityScale = d3.scaleSqrt().domain([0, maxValue]).range([0.2, 0.85]);
  const position = new Map();
  laid.nodes.forEach((node) => {
    node.r = 6;
    position.set(node.id, { x: (node.x0 + node.x1) / 2, y: (node.y0 + node.y1) / 2, r: 6 });
  });
  state.positions = position;

  const link = viewport
    .append("g")
    .attr("class", "graph-links")
    .selectAll("path")
    .data(laid.links)
    .join("path")
    .attr("class", "graph-link")
    .attr("d", d3.sankeyLinkHorizontal())
    .attr("stroke-width", (item) => Math.max(1, item.width))
    .attr("stroke-opacity", (item) => opacityScale(item.value));

  link.append("title").text(linkTooltip);

  const node = viewport
    .append("g")
    .attr("class", "graph-nodes")
    .selectAll("g")
    .data(laid.nodes, (item) => item.id)
    .join("g")
    .attr("class", (item) => `node-group sankey ${nodeRoleClass(item)}${item.id === state.selected ? " is-selected" : ""}`);

  node
    .append("rect")
    .attr("class", "node-bar")
    .attr("x", (item) => item.x0)
    .attr("y", (item) => item.y0)
    .attr("width", (item) => item.x1 - item.x0)
    .attr("height", (item) => Math.max(2, item.y1 - item.y0))
    .attr("rx", 2.5);

  node
    .append("text")
    .attr("class", (item) => `node-label${labelsByDefault(item) ? " is-shown" : ""}`)
    .attr("x", (item) => (item.x0 < width / 2 ? item.x1 + 9 : item.x0 - 9))
    .attr("y", (item) => (item.y0 + item.y1) / 2)
    .attr("dy", "0.35em")
    .attr("text-anchor", (item) => (item.x0 < width / 2 ? "start" : "end"))
    .text(nodeLabelText);

  node.append("title").text(nodeTooltip);
  placeSankeyLabels(node, width);

  // The amount on the band, not only in its tooltip: the legend promised "exact
  // amount on hover", and on a phone there is no hover at all. This belongs in
  // the sankey renderer, which is the only place a laid-out link exists.
  const linkLabels = viewport
    .append("g")
    .attr("class", "graph-link-labels")
    .selectAll("text")
    .data(laid.links)
    .join("text")
    .attr("class", "graph-link-label")
    .attr("x", (item) => (item.source.x1 + item.target.x0) / 2)
    .attr("y", (item) => (item.y0 + item.y1) / 2)
    .attr("dy", "0.32em")
    .attr("text-anchor", "middle")
    .text((item) => assetText(item.token, item.asset_standard, item.amount ?? item.value, item.count));
  // The band carries the same tooltip as a Node Link edge: the Sankey is the view
  // a buyer opens second, and it told a different story about the same token.
  linkLabels.append("title").text((item) => linkTooltip(item));
  placeLinkLabels(linkLabels);

  node.on("click", (event, item) => {
    event.stopPropagation();
    if (item.isBucket) return;
    toggleWalletFocus(item.id);
  });

  bindNodeInteractions(node, graph.payload);

  if (animate) {
    node
      .select(".node-bar")
      .attr("height", 0)
      .transition()
      .duration(480)
      .ease(d3.easeCubicOut)
      .attr("height", (item) => Math.max(2, item.y1 - item.y0));

    link.attr("stroke-opacity", 0).transition().duration(520).ease(d3.easeCubicOut).attr("stroke-opacity", (item) => opacityScale(item.value));
  }
}

// Three amounts printed on one line are three amounts nobody reads. The bands
// between the same two nodes are thin and adjacent, so their labels land within
// a few pixels of each other. Keep the labels that fit and drop the rest: every
// band still carries its exact amount in its tooltip, and the legend says so.
function placeLinkLabels(selection) {
  // Two amounts printed over each other are two amounts nobody reads, and on a
  // graph the reader is meant to follow, that is the one place it must not
  // happen. Boxes are measured after the whole chart has laid out - node labels
  // move after they are created, which is how an amount ended up printed inside
  // one - and a label that collides moves along its own perpendicular, then
  // along its edge, and only shrinks to 8px and finally marks the edge if no
  // position fits. A dot is a promise of a number nobody on a phone can collect,
  // so it is the last resort, not the first.
  const run = () => {
    const PAD = 5;
    const PERP = [0, 7, -7, 12, -12, 17, -17, 22, -22, 27, -27];
    // Along the edge is the move that clears a node: the circle sits at one end
    // of a line that may be 200px long, so the search has to reach past a
    // quarter of the way before it gives up and rings the edge.
    const ALONG = [0, 0.1, -0.1, 0.2, -0.2, 0.3, -0.3, 0.4, -0.4, 0.5, -0.5, 0.6, -0.6, 0.7, -0.7];
    // A crowded phone canvas fits more numbers at 8px than at 10, and a small
    // number in the right place beats a dot that promises one nobody can collect.
    const SIZES = [10, 8, 7];
    const placed = [];
    const svgRoot = selection.node() && selection.node().ownerSVGElement;
    const viewBox = svgRoot && svgRoot.viewBox && svgRoot.viewBox.baseVal;
    const bounds = {
      width: (viewBox && viewBox.width) || (svgRoot && svgRoot.clientWidth) || 0,
      height: (viewBox && viewBox.height) || (svgRoot && svgRoot.clientHeight) || 0,
    };
    const boxOf = (node) => {
      let box = null;
      try {
        box = node.getBBox();
      } catch (error) {
        box = null;
      }
      if (!box || (!box.width && !box.height)) return null;
      return {
        x: box.x - PAD,
        y: box.y - PAD,
        right: box.x + box.width + PAD,
        bottom: box.y + box.height + PAD,
      };
    };
    // Node labels are drawn inside a group translated to the node, and they move
    // after creation, so their own bounding box is in that group's coordinates.
    // Translate it back into the canvas space the amounts live in.
    if (svgRoot) {
      svgRoot.querySelectorAll(".node-group").forEach((group) => {
        const match = /translate\(([-\d.]+)[,\s]+([-\d.]+)\)/.exec(group.getAttribute("transform") || "");
        const gx = match ? Number(match[1]) : 0;
        const gy = match ? Number(match[2]) : 0;
        // The dot itself, not only its label: a number drawn through a node reads
        // as a node with a smudge on it, and the dot is 19px wide on the root.
        // The drawn radius, not the attribute: the dot animates up from r=0, so a
        // box measured a frame after the chart appears is a box of nothing. The
        // datum is what the dot is on its way to being.
        const datum = group.__data__ || {};
        const radius = Number(datum.r) || 0;
        if (radius > 0) {
          const clear = radius + 2;
          placed.push({
            x: gx - clear,
            y: gy - clear,
            right: gx + clear,
            bottom: gy + clear,
          });
        }
        const label = group.querySelector(".node-label");
        if (!label || !label.classList.contains("is-shown")) return;
        const box = boxOf(label);
        if (!box) return;
        placed.push({
          x: box.x + gx,
          y: box.y + gy,
          right: box.right + gx,
          bottom: box.bottom + gy,
        });
      });
    }
    const collides = (rect) =>
      placed.some(
        (other) => rect.x < other.right && rect.right > other.x && rect.y < other.bottom && rect.bottom > other.y,
      );
    const inside = (rect) =>
      !bounds.width ||
      !bounds.height ||
      (rect.x >= 0 && rect.y >= 0 && rect.right <= bounds.width && rect.bottom <= bounds.height);
    selection.nodes().forEach((node) => {
      const base = node.__base || { x: Number(node.getAttribute("x")), y: Number(node.getAttribute("y")) };
      const perp = node.__perp || { x: 0, y: -1 };
      const along = node.__along || { x: 0, y: 0 };
      node.style.display = "";
      let fitted = false;
      for (const size of SIZES) {
        if (fitted) break;
        node.style.fontSize = size === 10 ? "" : `${size}px`;
        for (const shift of ALONG) {
          if (fitted) break;
          for (const offset of PERP) {
            node.setAttribute("x", base.x + along.x * shift + perp.x * offset);
            node.setAttribute("y", base.y + along.y * shift + perp.y * offset);
            const rect = boxOf(node);
            if (!rect) continue;
            if (!collides(rect) && inside(rect)) {
              placed.push(rect);
              fitted = true;
              break;
            }
          }
        }
      }
      if (fitted) return;
      node.style.fontSize = "";
      node.setAttribute("x", base.x);
      node.setAttribute("y", base.y);
      node.style.display = "none";
      const group = node.parentNode;
      const key = `dot-${Math.round(base.x)}-${Math.round(base.y)}`;
      if (group && !group.querySelector(`[data-edge-dot="${key}"]`)) {
        const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        dot.setAttribute("class", "graph-edge-amount-dot");
        dot.setAttribute("cx", base.x);
        dot.setAttribute("cy", base.y);
        dot.setAttribute("r", 2.4);
        dot.setAttribute("data-edge-dot", key);
        group.appendChild(dot);
      }
    });
  };
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(run);
  else run();
}

// Sankey labels sit beside their bar, so they only collide vertically: keep the
// important ones in priority order and drop the rest rather than stack text.
function placeSankeyLabels(selection, width) {
  const priority = (node) => {
    if (node.isRoot) return 0;
    if (node.isExit) return 1;
    if (node.rank) return 1 + node.rank;
    if (node.isBucket) return 8;
    if (node.isFinding) return 9;
    return 20;
  };
  const placed = [];
  selection
    .sort((a, b) => priority(a) - priority(b))
    .each(function (item) {
      const label = d3.select(this).select(".node-label");
      const text = label.text() || "";
      const anchor = label.attr("text-anchor");
      const x = Number(label.attr("x"));
      const y = Number(label.attr("y"));
      const labelWidth = text.length * 5.7;
      const left = anchor === "end" ? x - labelWidth : x;
      const box = { left, right: left + labelWidth, top: y - 7, bottom: y + 6 };
      const inside = box.left > 2 && box.right < width - 2;
      const clash = placed.some((other) => box.left < other.right && other.left < box.right && box.top < other.bottom && other.top < box.bottom);
      if (!inside || clash) {
        label.classed("is-shown", false);
        return;
      }
      placed.push(box);
      label.classed("is-shown", true);
    });
}

function toggleWalletFocus(id) {
  const graph = state.graph;
  if (!graph || !graph.byId.has(id)) return;
  if (state.selected === id && state.expanded.has(id)) {
    state.expanded.delete(id);
  } else {
    state.expanded.add(id);
  }
  state.selected = id;
  renderChart(state.payload, { animate: false });
}

function resetFocus() {
  state.expanded.clear();
  state.pinned.clear();
  renderChart(state.payload, { animate: false });
}

function renderLegendOverlay() {
  if (state.legendDismissed) return;

  const existing = workspacePanel.querySelector(".graph-legend");
  if (existing) existing.remove();

  const legend = document.createElement("div");
  legend.className = "graph-legend";
  legend.innerHTML = `
    <div class="graph-legend-title">
      <span>Legend</span>
      <button class="graph-legend-close" title="Dismiss legend">&times;</button>
    </div>
    <div class="legend-item"><span class="legend-dot role-root"></span> Root</div>
    <div class="legend-item"><span class="legend-dot role-exit"></span> Exit hop</div>
    <div class="legend-item"><span class="legend-dot role-finding"></span> Rule finding</div>
    <div class="legend-item"><span class="legend-dot role-venue"></span> Exchange / bridge</div>
    <div class="legend-item"><span class="legend-dot role-plain"></span> Wallet</div>
    ${
      state.mode === "sankey" && state.sankeySummary
        ? '<div class="legend-item"><span class="legend-dot role-bucket"></span> Grouped wallets (count on the label)</div>'
        : ""
    }
    <div class="legend-item legend-line"><span></span> ${
      state.mode === "sankey"
        ? "band width = square root of value moved, exact amount on hover"
        : "width and opacity = value moved; the thinnest line is still drawn; a dot on a line marks an amount shown on hover"
    }</div>
  `;

  legend.querySelector(".graph-legend-close").addEventListener("click", () => {
    state.legendDismissed = true;
    legend.remove();
  });

  workspacePanel.append(legend);
}

function highlightAndCenterNode(address) {
  const id = String(address || "").toLowerCase();
  if (!state.graph || !state.graph.byId.has(id)) return;
  state.selected = id;
  state.pinned.add(id);
  state.expanded.add(id);
  renderChart(state.payload, { animate: false });

  const point = state.positions?.get(id);
  if (!point || !state.svg || !state.zoom) return;
  const { width, height } = chartSize();
  const scale = Math.max(1, state.transform?.k || 1);
  const transform = d3.zoomIdentity
    .translate(width / 2 - point.x * scale, height / 2 - point.y * scale)
    .scale(scale);
  state.svg.transition().duration(420).call(state.zoom.transform, transform);
}

function resetSvg(width, height) {
  chart.className = "chart";
  chart.replaceChildren();
  hideGraphPopup();
  if (state.simulation) {
    state.simulation.stop();
    state.simulation = null;
  }
  const svg = d3
    .select(chart)
    .append("svg")
    .attr("viewBox", [0, 0, width, height])
    .attr("role", "img");
  const viewport = svg.append("g");
  const zoom = d3
    .zoom()
    .scaleExtent([0.4, 4])
    .on("zoom", (event) => {
      viewport.attr("transform", event.transform);
      state.transform = event.transform;
    });
  svg.call(zoom);
  if (state.transform) {
    svg.call(zoom.transform, state.transform);
  }
  state.svg = svg;
  state.zoom = zoom;
  return { svg, viewport };
}

function chartSize() {
  const rect = chart.getBoundingClientRect();
  return {
    width: Math.max(320, Math.floor(rect.width || 640)),
    height: Math.max(320, Math.floor(rect.height || 420)),
  };
}

/**
 * True when every link in the case came out of one transaction.
 *
 * A window that holds a single transaction is the strongest thing this tool can
 * say about a case: 78 links, two tokens and seven wallets, all read from one
 * on-chain event rather than stitched together from a week of unrelated
 * transfers. It also answers the question the graph raises by itself, which is why
 * one hash appears on every edge.
 */
function singleTransaction(payload) {
  const hashes = new Set();
  for (const link of payload?.links || []) {
    if (link.tx_hash) hashes.add(String(link.tx_hash));
    if (hashes.size > 1) return null;
  }
  if (hashes.size !== 1) return null;
  const [hash] = hashes;
  // The transfers are the decoded events; the links are what the graph draws,
  // because a transfer is drawn wallet to transaction to wallet. Saying "78
  // transfer legs" when 45 transfers produced them is the kind of number that
  // reads precise and is wrong.
  const transfers = Number(payload?.metadata?.decoded_event_count) || 0;
  return { hash, transfers, links: (payload?.links || []).length };
}

/**
 * One amount, named for the asset that carried it.
 *
 * The canvas prints amounts with no suffix, but a band label and a tooltip have
 * room for the name, and the name has to be the edge's own: a BSIDE band labelled
 * with the fungible token the case is about is the same false label the value rows
 * stopped printing. A non-fungible edge is counted in units.
 */
function assetText(token, standard, amount, count) {
  const symbol = String(token || "");
  const named = symbol && !looksPlaceholderToken(symbol) ? symbol : String(state.amountUnitName || "");
  const units = /^(ERC721|TRC721)$/i.test(String(standard || ""));
  if (units) {
    return `${count || 1}${named ? ` ${named}` : ""} (ERC-721 units)`;
  }
  return `${formatAmount(amount)}${named ? ` ${named}` : ""}`;
}

function linkTooltip(edge) {
  // The name is the edge's own token, not the case's unit: an edge that carried
  // BSIDE must not be labelled with the fungible token the case is about, which is
  // the same mistake the value rows stopped making. A non-fungible edge is counted
  // in units, never printed as an amount.
  const amount = assetText(edge.token, edge.asset_standard, edge.amount ?? edge.value, edge.count);
  // A hash on its own line says what it is: without the label it read as the
  // token's contract, which it is not.
  const tx = edge.txHashes?.length ? edge.txHashes.slice(0, 5).map((hash) => `Tx: ${hash}`).join("\n") : "";
  const transfers = singleTransaction(state.payload)
    ? `${edge.count} transfer${edge.count === 1 ? "" : "s"}, all in this one transaction`
    : `Transfers: ${edge.count}`;
  return `${amount}\n${transfers}${tx ? `\n${tx}` : ""}`;
}

function nodeTooltip(item) {
  const role = item.role ? `\nRole: ${titleCase(item.role)}` : "";
  const risk = item.risk_score ? `\nRisk: ${Math.round(item.risk_score * 100)}%` : "";
  const subtitle = item.subtitle ? `\n${item.subtitle}` : "";
  const hint = item.report_hint ? `\n${item.report_hint}` : "";
  const note = item.sankeyNote ? `\n${item.sankeyNote}` : "";
  if (item.isBucket) {
    return `${item.memberCount} wallets grouped\nIn: ${formatAmount(item.total_in)}\nOut: ${formatAmount(
      item.total_out,
    )}${note}`;
  }
  return `${item.rawId || item.id}${subtitle}\nIn: ${formatAmount(item.total_in)}\nOut: ${formatAmount(item.total_out)}${role}${risk}${hint}${note}`;
}

function downloadJson(value, fileName) {
  const blob = new Blob([JSON.stringify(value, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = fileName;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(link.href);
}

function reportFileName(payload) {
  const profile = payload.metadata?.analysis_profile || "analysis";
  const target = String(payload.metadata?.target || "target").slice(0, 12).replace(/[^a-zA-Z0-9]/g, "");
  return `${profile}-${target || "target"}-report`;
}

function buildExportPackage(payload) {
  // The export is the artifact an investigator hands to a lawyer, so it carries
  // the same caveats as the screen: what the fetch never reached, which totals
  // are partial, and how much of the value is placed on a specific transfer.
  return {
    report_version: payload.report?.report_version || payload.metadata?.report_version || "1.1.0",
    metadata: payload.metadata,
    report: payload.report,
    anomalies: payload.anomalies,
    nodes: payload.nodes,
    links: payload.links,
    coverage: payload.coverage,
    conservation: payload.conservation,
    trail: payload.trail,
    provenance: provenanceLines(payload),
    // The ranking travels with the case file. It is the one judgement the tool
    // makes, so a handed-over document that omits it is not the case. The caveat
    // travels inside it: ml_risk.note carries the model's own words about what a
    // score is and is not, so the list can never arrive without them.
    ml_risk: payload.ml_risk,
    // And so do the two things behind that ranking, which the file used to drop.
    // value_read is what the decoder read per asset, and wallet_features is the
    // per-wallet input each score was computed from; without them a reader can
    // see the order and not check it. The methods page promises exactly this -
    // the per-feature contributions behind each score are meant to be checkable -
    // and a file that carries the judgement while withholding its inputs breaks
    // that promise in the one artifact a buyer hands to someone else.
    value_read: payload.value_read,
    wallet_features: payload.wallet_features,
  };
}

/**
 * The build, in the form both sample files print.
 *
 * The masthead printed the whole 40-character sha, which wrapped onto a second
 * line on the Ethereum sample while the TRON one - stamped with a seven
 * character id - fitted. Two documents from the same build should look the same.
 */
function shortBuild(value) {
  const text = String(value || "unknown").trim();
  return /^[0-9a-f]{12,}$/i.test(text) ? text.slice(0, 7) : text;
}

function buildReportHtml(payload) {
  const report = payload.report || {};
  const metadata = payload.metadata || {};
  const anomalies = payload.anomalies || [];
  const ml = payload.ml_risk || null;
  // A case file gets read in another country, and 12/28/2026 is a date half the
  // world reads as 12 August. The format is fixed rather than the reader's
  // locale for that reason; the time is the reader's own.
  const generated = new Date().toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });

  // A capped window is the normal case for a range pasted from a case note, and
  // the reader believes the top of the page long before they reach Warnings.
  const requestedFrom = metadata.requested_from_block;
  const requestedTo = metadata.requested_to_block;
  const windowCut =
    typeof requestedFrom === "number" &&
    (requestedFrom !== metadata.from_block ||
      (typeof requestedTo === "number" && requestedTo !== metadata.to_block));
  const cutNotice = windowCut
    ? `<p class="cut-notice"><b>Block window cut.</b> The request asked for blocks ${escapeHtml(String(requestedFrom))} - ${escapeHtml(String(requestedTo ?? metadata.to_block))}; this report read blocks ${escapeHtml(String(metadata.from_block))} - ${escapeHtml(String(metadata.to_block))} from the start of that range. Nothing outside the read range was fetched.</p>`
    : "";

  // A trace the budget stopped is not reproducible and is not whole, and the
  // coverage fields that say so live in a section a reader may never open. The
  // document says it on page one, with the numbers it actually has: a partial
  // report is allowed, a partial report that does not say so is not.
  const coverage = payload.coverage || {};
  const budgetCut =
    Boolean(coverage.stopped_early) ||
    (Number(coverage.blocks_not_read) > 0 && String(coverage.blocks_not_read_reason || "") === "budget");
  const sentence = (text) => {
    const clean = String(text || "").trim().replace(/\.?$/, ".");
    return clean ? clean.charAt(0).toUpperCase() + clean.slice(1) : "";
  };
  const cutSentence =
    sentence(coverage.window_cut_note) ||
    `${Number(coverage.blocks_read_for_tokens) || 0} of the ${Number(coverage.blocks_requested) || 0} blocks requested were read.`;
  const stopSentence = sentence(coverage.stopped_note);
  // The floor sentence is added once, and not at all when the note already says
  // it: the coverage note ends with it, and reading it twice makes the one
  // sentence a reader must believe look like boilerplate.
  const floorSentence = /floor/i.test(cutSentence + " " + stopSentence)
    ? ""
    : " Any total here is a floor rather than a whole.";
  const partialNotice = budgetCut
    ? `<p class="cut-notice"><b>Partial trace.</b> ${escapeHtml(cutSentence)}${
        stopSentence ? ` ${escapeHtml(stopSentence)}` : ""
      }${floorSentence}</p>`
    : "";

  const transferCount = Number(metadata.decoded_event_count || 0);
  const hopBlock = ml && ml.exit_hop
    ? `<div class="hop">
         <div class="hop-label">Exit hop</div>
         <div class="hop-addr">${escapeHtml(ml.exit_hop.address)}</div>
         <div class="hop-meta">${escapeHtml(formatAmount(ml.exit_hop.amount))} ${tokenText(ml.exit_hop.token_symbol, ml.exit_hop.token_address || ml.exit_hop.contract_address)}${nativeMark(ml.exit_hop.asset_standard)} left at block ${ml.exit_hop.block_number}</div>
         ${ml.exit_hop.entity ? entityFileLine(ml.exit_hop.entity) : ""}
         ${ml.exit_hop.entity && entityNoteText(ml.exit_hop.entity) ? `<div class="hop-meta">${escapeHtml(entityNoteText(ml.exit_hop.entity))}</div>` : ""}
       </div>`
    : transferCount === 0
      ? `<p class="muted">No transfers from this wallet appeared in the blocks read (${escapeHtml(String(metadata.from_block))} - ${escapeHtml(String(metadata.to_block))}), so there is no exit hop to report.</p>`
      : `<p class="muted">No exit hop: every transfer out of the traced wallet landed on an exchange or a contract.</p>`;

  // The freeze fact belongs in the document. The page states it in the freeze
  // block and the action list carries only the offer, so without this line the
  // exported file - the copy a buyer keeps and forwards - would offer a letter
  // without ever saying there is nowhere to send one on this case.
  const exchangeRolesInCase = (report.protocol_roles || []).filter(
    (role) => String(role.role || "") === "exchange_candidate",
  );
  const freezeLine = exchangeRolesInCase.length
    ? `<p class="freeze-line">${escapeHtml(countText(exchangeRolesInCase.length, "exchange"))} received funds in this trace, so a freeze request can be addressed to ${agreeText(exchangeRolesInCase.length, "it", "them")}.</p>`
    : '<p class="freeze-line">No exchange or custodian wallet was identified in this trace, so a freeze request has nowhere to go.</p>';

  // A case file that prints a Score / Band / Why it ranked table over an empty
  // list tells the reader to look at a ranking that was never produced. On a
  // chain the model does not rank, the table is replaced by the note that says
  // why, and the footer stops describing scores that are not there.
  // A band is a position in this case's order, not a verdict on the wallet. The
  // bare words "high" and "low" read as "guilty" and "not involved", and the
  // wallet that received and passed on the traced money can print in the lower
  // band: on the first real case the product was handed, it did. The label now
  // says what it is - a ranking - and the note under the table says the rest.
  const bandRankWord = (band) => {
    const word = String(band || "").trim().toLowerCase();
    if (word === "high") return "ranked higher";
    if (word === "medium") return "ranked mid";
    if (word === "low") return "ranked lower";
    return word;
  };
  const bandNote = (ml && ml.ranking && ml.ranking.length)
    ? `<p class="muted">A band is this model's position for a wallet against the other wallets in this case, not a
        finding about it. "Ranked lower" does not mean a wallet was uninvolved: a wallet that received the traced
        money and passed it on can print in the lower band, and the flow above and the rule findings are what say
        what a wallet did.</p>`
    : "";
  const rankingAvailable = !!(ml && ml.ranking && ml.ranking.length);
  // Two decimals put four different wallets on this case at "1.00", which reads
  // as four equal scores on a model whose whole point is an order. Four decimals
  // separate them; where even four do not, the row says so instead of leaving the
  // reader to wonder whether the printed number is the rank.
  const scoreText = (value) => Number(value).toFixed(4);
  const scoreCounts = new Map();
  if (rankingAvailable) {
    ml.ranking.forEach((row) => {
      const key = scoreText(row.score);
      scoreCounts.set(key, (scoreCounts.get(key) || 0) + 1);
    });
  }
  // The bands the ranking produced, and whether they separate anything. A band
  // stated beside every row and qualified in a paragraph further down the
  // document is the same defect as a total with no window: a reader who stops at
  // the table has read the band and not the thing that says it means nothing. So
  // the qualification goes in the header of the column that states the band.
  const rankingBands = ((ml && ml.ranking) || [])
    .map((row) => String(row.band || "").trim().toLowerCase())
    .filter(Boolean);
  const oneBand = rankingBands.length >= 2 && new Set(rankingBands).size === 1 ? rankingBands[0] : "";
  // The qualification goes in the table, above the rows, not in the column
  // header: a header cell is one narrow column wide, and the clause wrapped the
  // header to six lines in the printed document. A note row spans the table, so
  // it is read where the band is read and it costs the layout nothing.
  const oneBandRow = oneBand
    ? `<tr class="band-note-row"><td></td><td colspan="5" class="why"><span class="why-label">Band (order only)</span>
        All ${rankingBands.length} ranked wallets in this case are in the ${oneBand} band, so this column does not
        separate them.</td></tr>`
    : "";

  const rankingRows = rankingAvailable
    ? ml.ranking
        .map((row) => {
          // The contributions are log-odds, not counts. Printed bare beside a
          // Transfers column, "+20.00" read as "about 20 counterparties" for a
          // wallet that had 1,470, and "-7.15" read as a count next to 3,923.
          // The numbers stay - this is the document a charge sheet is built from
          // - and each one now says what it is.
          const why = (row.drivers || [])
            .slice(0, 3)
            .map(
              (driver) =>
                `${escapeHtml(driver.label)} (${driver.contribution >= 0 ? "+" : "&minus;"}${Math.abs(driver.contribution).toFixed(2)} log-odds)`,
            )
            .join(" &middot; ");
          const transfers = Number.isFinite(row.transfers_used) ? String(row.transfers_used) : "&ndash;";
          const key = scoreText(row.score);
          const peers = scoreCounts.get(key) > 1
            ? ml.ranking.filter((other) => other.rank !== row.rank && scoreText(other.score) === key)
            : [];
          const tieNote = peers.length
            ? `<span class="tie">same 4dp as ${peers.map((other) => `#${other.rank}`).join(", ")}</span>`
            : "";
          return `<tr>
            <td class="num">${escapeHtml(String(row.rank))}</td>
            <td class="addr">${escapeHtml(row.address)}${row.entity ? entityFileLine(row.entity) : ""}</td>
            <td class="num">${escapeHtml(key)}${tieNote}</td>
            <td>${escapeHtml(bandRankWord(row.band))}</td>
            <td class="num">${transfers}</td>
            <td class="src">${escapeHtml(
              row.history_source
                ? `${row.history_source}${row.history_fallback_from ? ` (fallback from ${row.history_fallback_from})` : ""}`
                : "\u2014",
            )}</td>
          </tr>
          <tr class="why-row">
            <td></td>
            <td colspan="5" class="why"><span class="why-label">What moved the score (log-odds)</span> ${why}</td>
          </tr>`;
        })
        .join("")
    : "";

  // A score is a function of the transfers behind it, so the case file says how
  // many that was, and says plainly where the list is short enough that the
  // score would move on one more transfer.
  const thinRows = rankingAvailable ? ml.ranking.filter((row) => row.evidence_note) : [];
  const thinNote = thinRows.length
    ? `<p class="muted">${thinRows.length} of the ${countText(ml.ranking.length, "ranked wallet")}
      ${agreeText(thinRows.length, "rests", "rest")} on fewer than twenty transfers, so those scores are less stable
      than one built on a fuller history.</p>`
    : "";

  // The person holding this document is the one deciding how far to trust a
  // high band, and the artifact's own flag has to reach them, not only the card
  // in the repository.
  const provisionalNote = rankingAvailable && ml && ml.provisional
    ? `<p class="muted">${escapeHtml(PROVISIONAL_SENTENCE)}</p>`
    : "";

  // The column header states the unit; the footnote states it again under the
  // table, because a reader who is scanning the numbers will not look up.
  const driverFoot = rankingAvailable
    ? `<p class="muted">Each contribution is the feature's push on the score in log-odds, not a count or an amount: a
        counterparty feature at +20.00 raised the score by twenty log-odds. The count behind that feature is
        unique_counterparty_count on the wallet's row in the exported payload's wallet_features.</p>`
    : "";
  // The engine sorts by score and then by address, so on a tie the order is
  // alphabetical. Saying the model separated those rows credited it with a
  // judgement it never made - and this sentence travels in the exported case
  // file, the one artefact a buyer forwards to somebody else. The numbers stay,
  // because a document that cannot be cited is worse than one that explains
  // itself.
  // The row shows three drivers because three is what fits. The document has to
  // carry all six and the intercept, or the arithmetic in it does not add up:
  // two rows could show the same three, sum to the same log-odds, and print two
  // different bands. This block is the row's own sum, so a reader can check it.
  const scoreArithmetic = rankingAvailable && (ml?.ranking || []).some((row) => (row.contributions || []).length)
    ? `<h2>How each score was reached</h2>
      <p class="muted">Each line is the whole sum, not the three largest terms: the intercept, every weighted
        contribution in the model, and the log-odds those add up to. The score is that log-odds through the
        logistic function, so the arithmetic can be checked by hand.</p>
      <table class="rank">
        <thead><tr><th>Rank</th><th>Wallet</th><th>Intercept and contributions (log-odds)</th><th>Log-odds</th><th>Score</th></tr></thead>
        <tbody>${(ml.ranking || [])
          .filter((row) => (row.contributions || []).length)
          .map((row) => {
            const terms = (row.contributions || [])
              .map((entry) => `${escapeHtml(entry.feature)} ${Number(entry.contribution) >= 0 ? "+" : ""}${Number(entry.contribution).toFixed(3)}`)
              .join(", ");
            const total = Number(row.intercept || 0) + (row.contributions || []).reduce((sum, entry) => sum + Number(entry.contribution || 0), 0);
            return `<tr>
              <td class="num">${escapeHtml(String(row.rank))}</td>
              <td class="addr">${escapeHtml(row.address)}</td>
              <td class="why">intercept ${Number(row.intercept || 0).toFixed(3)}: ${terms}</td>
              <td class="num">${total.toFixed(3)}</td>
              <td class="num">${Number(row.score).toFixed(4)}</td>
            </tr>`;
          })
          .join("")}</tbody>
      </table>`
    : "";

  // The count beside a score is the history the score was built on, and on a
  // widened wallet that is not the case window: the documented case has 45
  // decoded events and its top row says 3,923. The header and the footnote say
  // which, so the reader is not comparing two different quantities.
  const transfersFoot = rankingAvailable && (ml?.ranking || []).some((row) => Number(row.transfers_used) > 0)
    ? `<p class="muted">Transfers scored is the history each score was built on, not the transfers in this
        case: where a wallet's wider history was fetched, the score used that, and the count is that history.</p>`
    : "";

  const tieFoot = rankingAvailable && [...scoreCounts.values()].some((count) => count > 1)
    ? `<p class="muted">Rows that print the same score at four decimals are shown in a fixed order that is
        not the model's ranking: the numbers are there so a row can be cited, and they do not say one of these
        wallets is more suspicious than the next.</p>`
    : "";

  const rankingSection = rankingAvailable
    ? `<table class="rank ranking">
      <thead><tr><th>Rank</th><th>Wallet</th><th>Score</th><th>Band (order only)</th><th>Transfers scored</th><th>History</th></tr></thead>
      <tbody>${oneBandRow}${rankingRows}</tbody>
    </table>${bandNote}${transfersFoot}${driverFoot}${tieFoot}${thinNote}${provisionalNote}`
    : `<p class="muted">${escapeHtml(
        transferCount === 0
          ? "No ranking: no transfers were read in this window."
          : (ml && ml.note) || "No ranking is produced for this case.",
      )}</p>`;

  // Two different reasons for an empty ranking, and they are not the same
  // sentence: a chain that ranks nothing, and a window with nothing to rank.
  const rankingCaveat = rankingAvailable
    ? `Wallet scores rank suspects for triage. They are a ranking signal, not a probability, and each score
      lists the features that produced it. Rule findings are the substantiated evidence.`
    : transferCount === 0
      ? `No wallet is scored because no transfer was read in this window, so this case file carries no
      ranking. Rule findings are the substantiated evidence.`
      : `No wallet is scored on this chain, so this case file carries no ranking. Rule findings are the
      substantiated evidence.`;

  // The highlights and the actions both tell the reader to look at the dispersal
  // list, so a case file that prints the ranking without it sends them to a list
  // that is not in the document. Same rows as the screen and the same statement
  // of what the list is: value order, no score, and not a risk ranking.
  const mergedCandidates = mergeCandidates(report.ranked_dispersal_candidates || []);
  const candidates = mergedCandidates.rows;
  // One statement of the fact per row. The exchange flag is already in the
  // justification the server writes, so the row does not say it again, and a
  // row that carries a partial marker closes each sentence before the next.
  const candidateBasis = (cand) => {
    const close = (text) => {
      const trimmed = String(text || "").trim();
      if (!trimmed) return "";
      return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
    };
    const parts = [close(cand.justification)];
    if (cand.partial) {
      const note = cand.partial_note || "computed from partial transfer data";
      parts.push(close(`Partial: ${note.charAt(0).toLowerCase()}${note.slice(1)}`));
    }
    return parts.filter(Boolean).join(" ");
  };
  const candidateSection = candidates.length
    ? `<p class="muted">Where the value went, nearest first: ordered by hops from the traced wallet, then by how
        many assets the wallet moved. What each wallet received or routed, and whether it touches an exchange or a
        bridge. This is a structural list, not a risk ranking, and it does not add different assets together.${escapeHtml(
          combinedClause(mergedCandidates.combined),
        )}</p>
      <table class="rank">
        <thead><tr><th>Wallet</th><th>Hops</th><th>What it did</th></tr></thead>
        <tbody>${candidates
          .map(
            (cand) => `<tr>
            <td class="addr">${escapeHtml(cand.address)}</td>
            <td class="num">${escapeHtml(String(cand.hops))}</td>
            <td class="why">${escapeHtml(candidateBasis(cand))}</td>
          </tr>`,
          )
          .join("")}</tbody>
      </table>`
    : "";

  // A findings list that shows one medium finding and nothing else reads as a
  // window in which five rules found nothing, when what happened is that each
  // rule looked and stopped at a single condition. The case file carries the
  // record the screen shows, so a reader can tell those two apart.
  const outcomes = payload.rule_outcomes || [];
  const rulesSection = outcomes.length
    ? `<div class="rule-head"><span>Rule</span><span>Findings</span><span>What it saw</span></div>${outcomes
        .map(
          (row) => `<div class="rule-row">
            <span>${escapeHtml(titleCase(row.rule))}</span>
            <span class="num">${escapeHtml(String(row.findings))}</span>
            <span class="why">${escapeHtml(row.note || row.declined_by || "No candidates in this window.")}</span>
          </div>`,
        )
        .join("")}`
    : "";

  // A null here means "no transfer carried a block", and printing the word null
  // in a case file is a defect the reader has to interpret.
  const metricValue = (value) => (value === null || value === undefined || value === "" ? "\u2014" : String(value));
  const metricCells = Object.entries(report.key_metrics || {})
    .map(([key, value]) => `<div class="metric"><span>${escapeHtml(titleCase(key))}</span>${escapeHtml(metricValue(value))}</div>`)
    .join("");

  const list = (items, fallback) =>
    items && items.length
      ? `<ul>${items.map((line) => `<li>${escapeHtml(line)}</li>`).join("")}</ul>`
      : `<p class="muted">${fallback}</p>`;

  // The server composes this sentence from the bands and puts it in the actions.
  // A payload captured before that shipped does not carry it, so the document
  // composes the same sentence from the same bands rather than printing a
  // ranking whose band column separates nothing without saying so.
  const oneBandSentence =
    oneBand
      ? `All ${rankingBands.length} ranked wallets in this case are in the ${oneBand} band, so the band does not separate them: read the findings first.`
      : "";
  // The server composes the one-band sentence into the actions, so when the table
  // carries it in its note row the action copy is dropped: one fact, stated where
  // the band is read. The samples proved it - the printed page had it twice.
  const actionsWithBandNote = (report.recommended_actions || [])
    .map((line) => copyForRender(line, candidates.length, payload.coverage))
    .filter((line) => !(oneBand && line.includes("the band does not separate them")));
  // Not pushed into the actions any more: the column header states the band and
  // carries the qualification in the same line, so repeating it at the foot of
  // the document is a second copy of one fact - the thing this file keeps
  // removing. oneBandSentence stays for the payloads that already carry it.

  const roles = (report.protocol_roles || []).map(
    (role) =>
      // A bare percentage beside a role reads as the model's confidence that this
      // wallet did something wrong. It is not: it is a rule score over the case's
      // own graph - degree, counterparties, balance - so it says so.
      `<li><strong>${escapeHtml(titleCase(role.role))}</strong> <span class="addr">${escapeHtml(role.address)}</span> <span class="muted">rule match ${Math.round(role.confidence * 100)}%</span></li>`,
  );
  const findings = dedupeFindings(anomalies).map(
    (finding) =>
      `<li><strong>${escapeHtml(titleCase(finding.type))}</strong> <span class="muted">${escapeHtml(finding.severity)}${
        finding.node ? ` - ${escapeHtml(finding.node)}` : ""
      }</span> ${escapeHtml(finding.description)}</li>`,
  );

  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>${escapeHtml(report.title || "Investigation Report")} - Skelf</title>
    <style>
      @page { size: A4; margin: 18mm 16mm; }
      * { box-sizing: border-box; }
      body {
        margin: 0; padding: 20px 24px 24px;
        background: #faf8f4; color: #17150f;
        font-family: "Inter", "Helvetica Neue", Arial, sans-serif;
        font-size: 11px; line-height: 1.45;
      }
      .masthead { display: flex; justify-content: space-between; align-items: baseline;
        border-bottom: 1px solid #17150f; padding-bottom: 10px; }
      .masthead span { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 9px;
        letter-spacing: 0.22em; text-transform: uppercase; color: #6f6a5f; }
      h1 { font-family: "Iowan Old Style", Palatino, Georgia, serif; font-weight: 400;
        font-size: 30px; letter-spacing: -0.02em; margin: 18px 0 4px; }
      .lede { margin: 0 0 14px; color: #6f6a5f; max-width: 62ch; }
      .meta { display: flex; flex-wrap: wrap; gap: 18px; padding: 10px 0 14px;
        border-top: 1px solid #d6cfc1; border-bottom: 1px solid #d6cfc1;
        font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 10px; color: #6f6a5f; }
      .meta b { color: #17150f; font-weight: 500; }
      h2 { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 9.5px;
        letter-spacing: 0.22em; text-transform: uppercase; color: #6f6a5f;
        margin: 13px 0 6px; font-weight: 500; }
      .hop { border-left: 2px solid #b8471f; padding: 4px 0 4px 14px; margin-bottom: 12px; }
      .hop-label { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 9px;
        letter-spacing: 0.22em; text-transform: uppercase; color: #b8471f; }
      .hop-addr { font-family: "Iowan Old Style", Palatino, Georgia, serif; font-size: 16px;
        white-space: nowrap; word-break: normal; margin: 2px 0; }
      .hop-meta { color: #6f6a5f; font-size: 10.5px; }
      table.rank { width: 100%; border-collapse: collapse; font-size: 10.5px; }
      table.rank th { text-align: left; font-family: ui-monospace, "SF Mono", Menlo, monospace;
        font-size: 8.5px; letter-spacing: 0.16em; text-transform: uppercase; color: #6f6a5f;
        font-weight: 500; padding: 0 8px 6px 0; border-bottom: 1px solid #d6cfc1; }
      table.rank td { padding: 4px 8px 4px 0; border-bottom: 1px solid #e6e0d5; vertical-align: top; }
      .num, .addr { font-family: ui-monospace, "SF Mono", Menlo, monospace; }
      /* An address is the one thing a reader copies out of a case file, so it
         prints on one line. word-break: break-all split a 42-character address
         across three lines at the natural column width, and a broken address
         cannot be pasted into an explorer or compared against anything. The
         type is smaller rather than the address shorter, and the table is
         allowed to be wider than the page before an address is wrapped. */
      .addr { white-space: nowrap; word-break: normal; overflow-wrap: normal; }
      table.rank .addr { font-size: 8.5px; }
      table.rank { table-layout: auto; }
      .why { color: #6f6a5f; }
      /* A four-decimal score and the line that says two rows print the same one
         need room of their own; at the natural column width the note wraps. */
      /* The narrow columns were collapsing to whatever the address left them:
         Band measured 41px and wrapped "ranked higher" onto two lines, Transfers
         scored 33px. Fixed layout with a width per column, and the column that
         made the table worth reading is no longer a column at all - the
         contributions run the full page width under their row, where a sentence
         belongs, instead of wrapping into four lines in 209px. */
      table.rank.ranking { table-layout: fixed; }
      .ranking th:nth-child(1), .ranking td:nth-child(1) { width: 26px; }
      .ranking th:nth-child(2), .ranking td:nth-child(2) { width: 236px; }
      .ranking th:nth-child(3), .ranking td:nth-child(3) { width: 92px; }
      .ranking th:nth-child(4), .ranking td:nth-child(4) { width: 84px; }
      .ranking th:nth-child(5), .ranking td:nth-child(5) { width: 64px; }
      .ranking th:nth-child(6), .ranking td:nth-child(6) { width: 92px; }
      .ranking .why-row td { border-bottom: 1px solid #e6e0d5; padding-top: 0; }
      .ranking .why-label { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 8px;
        letter-spacing: 0.14em; text-transform: uppercase; color: #6f6a5f; }
      /* The address column takes what it needs and no more, so the last column
         keeps a readable width. Without this the contributions wrapped into six
         narrow lines per row and the table stopped being scannable - the address
         fix cost the column that makes the ranking worth reading. */
      .ranking th:last-child, .ranking td:last-child { min-width: 196px; }
      .file-entity { font-size: 8.5pt; color: #333; margin-top: 2pt; }
      .tie { display: block; font-size: 8px; color: #6f6a5f; margin-top: 2px; }
      .metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1px; background: #e6e0d5; }
      .metric { background: #faf8f4; padding: 6px 10px; }
      .metric span { display: block; font-family: ui-monospace, "SF Mono", Menlo, monospace;
        font-size: 8.5px; letter-spacing: 0.16em; text-transform: uppercase; color: #6f6a5f; }
      ul { margin: 0; padding-left: 16px; }
      li { margin-bottom: 2px; }
      .muted { color: #6f6a5f; }
      /* The caveats are one block: a page that starts in the middle of them
         reads as a document that ran out of room rather than one that closed. */
      .caveats { break-inside: avoid; page-break-inside: avoid; }
      .caveat { margin-top: 18px; padding-top: 10px; border-top: 1px solid #d6cfc1;
        font-size: 9.5px; color: #6f6a5f; }
      /* A section heading left at the foot of a page, or a table row split
         across two, is the difference between a document that reads as a case
         file and one that reads as a printout. */
      h2 { break-after: avoid; page-break-after: avoid; }
      table.rank tr, li, .metrics, .hop, .caveat { break-inside: avoid; page-break-inside: avoid; }
      /* The rule record is a list of blocks rather than a table: a browser
         breaks a table row wherever it runs out of page, and a row cut in half
         is a rule that reads as if it declined for no reason. */
      .rule-head, .rule-row { display: grid; grid-template-columns: 132px 62px 1fr; gap: 8px; }
      .rule-head { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 8.5px;
        letter-spacing: 0.16em; text-transform: uppercase; color: #6f6a5f;
        padding-bottom: 6px; border-bottom: 1px solid #d6cfc1; }
      .rule-row { padding: 5px 0; border-bottom: 1px solid #e6e0d5;
        .cut-notice { border-left: 3px solid #b45309; padding: 8px 12px; margin: 12px 0; background: #fffbeb; }
        break-inside: avoid; page-break-inside: avoid; }
      .freeze-line { margin: 8px 0 0; font-size: 10.5px; color: #2b2620; }
      @media print { body { background: #fff; padding: 0; } }
    </style>
  </head>
  <body>
    <div class="masthead">
      <span>Skelf - crypto flow analysis</span>
      <span>${escapeHtml(generated)} · build ${escapeHtml(
        shortBuild(metadata.build || payload.metadata?.build),
      )} · report ${escapeHtml(String(report.report_version || "unknown"))}</span>
    </div>
    <h1>${escapeHtml(report.title || "Investigation Report")}</h1>
    ${report.plain_summary ? `<p class="plain-summary">${escapeHtml(report.plain_summary)}</p>` : ""}
    <p class="lede">${escapeHtml(report.summary || "")}</p>
    ${cutNotice}
    ${partialNotice}
    <div class="meta">
      <span>Chain <b>${escapeHtml(metadata.chain || "")}</b></span>
      <span>Target <b>${escapeHtml(metadata.target || "")}</b></span>
      <span>Blocks <b>${escapeHtml(String(metadata.from_block))} - ${escapeHtml(String(metadata.to_block))}</b></span>
      <span>Report <b>${escapeHtml(report.title || titleCase(String(metadata.analysis_profile || "")))}</b></span>
    </div>

    <h2>Where the money went</h2>
    ${hopBlock}
    ${freezeLine}
    ${rankingSection}
    ${scoreArithmetic}

    <h2>Dispersal candidates</h2>
    ${candidateSection || '<p class="muted">No dispersal candidates in this window.</p>'}

    <h2>Key metrics</h2>
    <div class="metrics">${metricCells}</div>

    <h2>Highlights</h2>
    ${list((report.highlights || []).map((line) => copyForRender(line, candidates.length, payload.coverage)), "No highlights recorded.")}

    <h2>Recommended actions</h2>
    ${list(actionsWithBandNote, "No recommended actions recorded.")}

    <h2>Protocol roles</h2>
    <p class="muted">A role is a rule match over this case's own graph - how many wallets paid it, how many it
      paid, how many tokens passed through and whether the two sides balance - not a model score and not a
      statement that the wallet did anything wrong. The percentage is that rule's score, and the formula caps
      it, so a wallet with twelve out-edges and one with eighteen can both print the same figure.</p>
    ${roles.length ? `<ul>${roles.join("")}</ul>` : `<p class="muted">No protocol roles identified.</p>`}

    <h2>Findings</h2>
    ${findings.length ? `<ul>${findings.join("")}</ul>` : `<p class="muted">No findings.</p>`}

    <h2>Rules checked</h2>
    ${rulesSection || '<p class="muted">No rule records for this case.</p>'}

    <h2>Warnings</h2>
    ${list(metadata.warnings, "No warnings.")}

    <div class="caveats">
      <h2>What this trace does not prove</h2>
      ${list(provenanceLines(payload), "No caveats recorded for this case.")}

      <div class="caveat">
        ${rankingCaveat}
        ${ml && ml.note && !(transferCount === 0) ? `<p>${escapeHtml(ml.note)}</p>` : ""}
      </div>
    </div>
  </body>
</html>`;
}

// The case file is a file. It used to open the browser's print dialog and leave
// the buyer to find "Save as PDF" and name it themselves, which is not an export
// and is not what a document handed to a lawyer should depend on.
//
// pdf-lib is fetched on the click and never on page load: a visitor who does not
// export does not download it. The print view stays as the fallback for a browser
// that refuses the download, so the worst case is the behaviour we already had.
// The build is stamped into the page and every static file the HTML loads
// carries it, but these two are loaded from JavaScript and missed it: a
// returning visitor kept yesterday's case-file builder from cache, so a fix to
// the download was invisible to exactly the people who already hold cases.
const ASSET_BUILD = (() => {
  try {
    const meta = document.querySelector && document.querySelector('meta[name="skelf-build"]');
    return (meta && meta.content) || "";
  } catch (error) {
    return "";
  }
})();
const versioned = (path) => (ASSET_BUILD ? `${path}?v=${encodeURIComponent(ASSET_BUILD)}` : path);
const PDF_LIB_SRC = versioned("/static/vendor/pdf-lib.min.js");
const CASE_FILE_SRC = versioned("/static/case-file.js");
let caseFileLoading = null;

// The paid tier wraps this. Export is one of the things paid buys, so the gate is
// a single function that returns true or false and can be replaced without
// touching the builder.
function loadScript(src) {
  return new Promise((resolve, reject) => {
    const tag = document.createElement("script");
    tag.src = src;
    tag.onload = () => resolve();
    tag.onerror = () => reject(new Error(`Could not load ${src}`));
    document.head.appendChild(tag);
  });
}

function loadCaseFileBuilder() {
  if (window.buildCaseFilePdf) return Promise.resolve(window.buildCaseFilePdf);
  if (!caseFileLoading) {
    caseFileLoading = loadScript(PDF_LIB_SRC)
      .then(() => loadScript(CASE_FILE_SRC))
      .then(() => window.buildCaseFilePdf)
      .catch((error) => {
        caseFileLoading = null;
        throw error;
      });
  }
  return caseFileLoading;
}

function exportPdf(payload) {
  // No tier check: the pricing page lists PDF and JSON export on the free tier
  // and on every paid one, so export is not the differentiator. Depth, case count
  // and keeping the case are. A gate here made the page a promise the app broke.
  setStatus("Building the case file...");
  loadCaseFileBuilder()
    // The caveats are built once, from the payload, and passed to the exporter:
    // the PDF's "What this trace does not prove" section is the same list the page
    // shows, rather than a second lookup that can find nothing.
    .then((build) =>
      build(payload, {
        caveats: provenanceLines(payload),
        actions: (payload.report?.recommended_actions || []).map((line) =>
          copyForRender(
            line,
            mergeCandidates(payload.report?.ranked_dispersal_candidates || []).rows.length,
            payload.coverage,
          ),
        ),
      }),
    )
    .then((bytes) => {
      const blob = new Blob([bytes], { type: "application/pdf" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${reportFileName(payload)}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      setStatus(`Case file downloaded: ${reportFileName(payload)}.pdf`);
    })
    .catch((error) => {
      // The download path failed: hand the buyer the document the old way rather
      // than a dead button, and say which happened.
      setStatus("Could not build the file, opening the print view instead", true);
      printReport(payload);
    });
}

function printReport(payload) {
  const printWindow = window.open("", "_blank", "width=900,height=1200");
  if (!printWindow) {
    setStatus("Popup blocked", true);
    return;
  }
  printWindow.document.write(buildReportHtml(payload));
  printWindow.document.close();
  printWindow.focus();
  setTimeout(() => printWindow.print(), 400);
}

/**
 * The exchanges this trace sent funds to, with the transfer that reached each.
 *
 * A wallet counts as an exchange when the registry names it, not when the role
 * tag says it behaves like one: a letter addressed to "an exchange" cannot be
 * sent to anyone. A tagged wallet the registry does not know is returned
 * separately, so the gap is reported rather than silently dropped.
 */
function exchangeTouchpoints(payload) {
  const nodes = payload.nodes || [];
  const links = payload.links || [];
  const exchanges = new Map();
  const unnamed = [];

  nodes.forEach((node, index) => {
    if (!node || node.kind !== "wallet") {
      return;
    }
    const known = exchangeRegistry.byAddress.get(String(node.id).toLowerCase());
    const looksLikeExchange =
      node.role === "exchange_candidate" || (node.tags || []).includes("exchange_candidate");
    if (!known) {
      if (looksLikeExchange) {
        unnamed.push(node.id);
      }
      return;
    }
    // The whole registry entry travels with the touchpoint: the freeze line names
    // it, and the name alone is a weaker claim than the source and read date.
    exchanges.set(index, { name: known.name, address: node.id, label: known.label || "", entity: known, transfers: [] });
  });

  const row = (link, wallet) => ({
    wallet,
    amount: Number(link.value) || 0,
    token: link.token || "",
    contract: link.contract_address || "",
    timestamp: link.timestamp ?? null,
    block: link.block_number ?? null,
    tx: link.tx_hash || "",
  });

  for (const [index, exchange] of exchanges) {
    const seen = new Set();
    for (const link of links) {
      if (link.target !== index) {
        continue;
      }
      const source = nodes[link.source];
      if (!source) {
        continue;
      }
      const senders = [];
      if (source.kind === "wallet") {
        senders.push(source.id);
      } else if (source.kind === "transaction") {
        // A transfer is drawn wallet -> transaction -> wallet, so the wallet
        // that sent it sits behind the transaction node.
        for (const inbound of links) {
          if (inbound.target !== link.source) {
            continue;
          }
          const sender = nodes[inbound.source];
          if (sender && sender.kind === "wallet") {
            senders.push(sender.id);
          }
        }
      }
      for (const sender of senders) {
        if (String(sender).toLowerCase() === String(exchange.address).toLowerCase()) {
          continue;
        }
        const item = row(link, sender);
        const key = `${item.wallet}|${item.tx}|${item.token}|${item.amount}`;
        if (seen.has(key)) {
          continue;
        }
        seen.add(key);
        exchange.transfers.push(item);
      }
    }
    exchange.transfers.sort((a, b) => b.amount - a.amount);
  }

  return {
    exchanges: [...exchanges.values()].filter((exchange) => exchange.transfers.length),
    unnamed,
  };
}

/**
 * The per-profile wording of a freeze letter, held to the same table as the
 * server's (app/services/complaint.py).
 *
 * The letter a visitor prints and the letter the API returns used to be two
 * separate templates, and they drifted: the printed one opened by asserting
 * funds were taken from the traced wallet under every profile, so a DeFi audit
 * export claimed a theft the case never made. Both sides now read their opening
 * and subject from this table, and a test renders this template per profile and
 * compares it with the server's strings.
 *
 * A profile that is not listed gets the cautious default, never the fraud
 * framing: the accident to avoid is a new review type quietly claiming a crime.
 */
const FREEZE_OPENINGS = {
  incident_response: "We are investigating the movement of suspected criminal proceeds traced on {chain}.",
  defi_audit: "We are reviewing the activity of a wallet on {chain} as part of a DeFi protocol audit. This letter asserts no theft and names no victim: the wallet below is the subject of the review, not a complainant.",
  compliance_reporting: "We are reviewing the activity of a wallet on {chain} for compliance reporting. This letter asserts no theft and names no victim: the wallet below is the subject of the review, not a complainant.",
};

const DEFAULT_FREEZE_OPENING = "We are reviewing the activity of a wallet on {chain} as part of an assessment. This letter asserts no theft and names no victim: the wallet below is the subject of the review, not a complainant.";

const FREEZE_SUBJECTS = {
  incident_response: "Urgent: freeze and KYC preservation request - suspected fraud proceeds ({reference})",
  defi_audit: "Review request: wallet activity under a DeFi protocol audit - freeze and record preservation ({reference})",
  compliance_reporting: "Review request: wallet activity for compliance reporting - freeze and record preservation ({reference})",
};

const DEFAULT_FREEZE_SUBJECT = "Review request: wallet activity and record preservation ({reference})";

function freezeOpening(profile, chainName) {
  const template = FREEZE_OPENINGS[profile] || DEFAULT_FREEZE_OPENING;
  return template.replace("{chain}", chainName);
}

function freezeSubject(profile, reference) {
  const template = FREEZE_SUBJECTS[profile] || DEFAULT_FREEZE_SUBJECT;
  return template.replace("{reference}", reference);
}

function exportFreezeRequest(payload) {
  const { exchanges } = exchangeTouchpoints(payload);
  if (!exchanges.length) {
    setStatus("No exchange in this trace");
    return;
  }
  const printWindow = window.open("", "_blank", "width=900,height=1200");
  if (!printWindow) {
    setStatus("Popup blocked", true);
    return;
  }
  printWindow.document.write(buildFreezeRequestHtml(payload, exchanges));
  printWindow.document.close();
  printWindow.focus();
  setTimeout(() => printWindow.print(), 400);
}

/**
 * One freeze request per exchange that received funds, as its own document.
 *
 * Everything in a letter is either read from the trace or a visible blank. It
 * asks for a freeze and for records to be kept; it does not claim a court order
 * or any other authority the investigator may not have, because a letter that
 * overstates its standing is the one a compliance team discards.
 */
function buildFreezeRequestHtml(payload, exchanges) {
  const metadata = payload.metadata || {};
  const chainKey = String(metadata.chain || "");
  const chainName = chainMeta.get(chainKey)?.display_name || titleCase(chainKey);
  const generated = new Date().toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  const stamp = (value) => {
    const seconds = Number(value);
    if (value === null || value === undefined || !Number.isFinite(seconds) || seconds <= 0) {
      return "not recorded";
    }
    return `${new Date(seconds * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC`;
  };
  const hopDepth = metadata.max_depth ?? "";
  const traced = `${chainName} blocks ${metadata.from_block} to ${metadata.to_block}`;
  const profile = String(metadata.analysis_profile || "incident_response");
  const reference = "[FIR / case number]";

  const letters = exchanges
    .map((exchange) => {
      const wallets = [...new Set(exchange.transfers.map((item) => item.wallet))];
      const rows = exchange.transfers
        .map(
          (item) => `<tr>
            <td class="addr">${escapeHtml(item.wallet)}<span class="tx">tx ${escapeHtml(item.tx || "not recorded")}</span></td>
            <td class="num">${escapeHtml(formatAmount(item.amount))}</td>
            <td>${tokenText(item.token, item.contract)}</td>
            <td class="num">${item.block === null || item.block === undefined ? "not recorded" : escapeHtml(String(item.block))}</td>
            <td class="num">${escapeHtml(stamp(item.timestamp))}</td>
          </tr>`,
        )
        .join("");

      return `<section class="letter">
        <p class="draft">Draft - review and sign before sending</p>
        <div class="masthead">
          <span>Skelf - crypto flow analysis</span>
          <span>${escapeHtml(generated)}</span>
        </div>
        <h1>Request to freeze traced funds and preserve records</h1>
        <div class="to">
          <p><b>To:</b> ${escapeHtml(exchange.name)} - Compliance / Law Enforcement Response Team</p>
          <p><b>Subject:</b> ${escapeHtml(freezeSubject(profile, reference))}</p>
        </div>

        <p>${escapeHtml(freezeOpening(profile, chainName))}
        The trace starts at the wallet <span class="addr">${escapeHtml(String(metadata.target || ""))}</span>
        on ${escapeHtml(chainName)}, covers ${escapeHtml(traced)} and the wallets up to ${escapeHtml(String(hopDepth))} hops
        from it, and was generated on ${escapeHtml(generated)}.</p>

        <p>${escapeHtml(countText(exchange.transfers.length, "transfer"))} in that trace reached
        ${escapeHtml(countText(wallets.length, "wallet"))} that block explorers list as belonging to
        ${escapeHtml(exchange.name)}:</p>

        <table>
          <thead><tr><th>Wallet and transaction</th><th>Amount</th><th>Token</th><th>Block</th><th>Time</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>

        <p>We ask that ${escapeHtml(exchange.name)} freeze the funds held in the account or accounts that received
        these transfers, and preserve the account, identity, login, device and withdrawal records for those accounts
        pending investigation. Please confirm receipt and quote the case reference above in any reply.</p>

        <div class="fill">
          <h2>Completed by the requesting investigator</h2>
          <dl>
            <div><dt>Complainant name</dt><dd></dd></div>
            <div><dt>Complainant contact</dt><dd></dd></div>
            <div><dt>FIR / case number</dt><dd></dd></div>
            <div><dt>Reporting officer and designation</dt><dd></dd></div>
            <div><dt>Police station or unit</dt><dd></dd></div>
            <div><dt>Investigating officer contact</dt><dd></dd></div>
            <div><dt>Date</dt><dd></dd></div>
            <div><dt>Signature</dt><dd></dd></div>
          </dl>
        </div>

        <p class="fine">This letter is a draft generated from a blockchain trace. It is not a legal order, and it does
        not claim that a court order, police direction or other legal authority exists. Check every address, amount,
        block and time against your own records before this is sent. Exchange wallets are matched against address tags
        published by block explorers${exchangeRegistry.asOf ? `, read on ${escapeHtml(exchangeRegistry.asOf)}` : ""}; a match means the
        wallet is labelled as belonging to the exchange, not that the exchange controls the receiving account.</p>
      </section>`;
    })
    .join("");

  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>Freeze request - ${escapeHtml(String(metadata.target || ""))} - Skelf</title>
    <style>
      @page { size: A4; margin: 20mm 18mm; }
      * { box-sizing: border-box; }
      body {
        margin: 0; padding: 20px 24px 24px;
        background: #faf8f4; color: #17150f;
        font-family: "Inter", "Helvetica Neue", Arial, sans-serif;
        font-size: 10.5px; line-height: 1.45;
      }
      .letter { break-after: page; page-break-after: always; }
      .letter:last-child { break-after: auto; page-break-after: auto; }
      .draft {
        margin: 0 0 12px; padding: 6px 10px;
        border: 1px solid #b8471f; color: #b8471f;
        font-family: ui-monospace, "SF Mono", Menlo, monospace;
        font-size: 9px; letter-spacing: 0.18em; text-transform: uppercase;
      }
      .masthead { display: flex; justify-content: space-between; align-items: baseline;
        border-bottom: 1px solid #17150f; padding-bottom: 8px; }
      .masthead span { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 9px;
        letter-spacing: 0.22em; text-transform: uppercase; color: #6f6a5f; }
      h1 { font-family: "Iowan Old Style", Palatino, Georgia, serif; font-weight: 400;
        font-size: 24px; letter-spacing: -0.02em; margin: 16px 0 12px; }
      h2 { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 9px;
        letter-spacing: 0.2em; text-transform: uppercase; color: #6f6a5f;
        margin: 16px 0 8px; font-weight: 500; }
      p { margin: 0 0 10px; max-width: 68ch; }
      .to p { margin: 0 0 4px; }
      .addr, .num { font-family: ui-monospace, "SF Mono", Menlo, monospace; word-break: break-all; }
      table { width: 100%; border-collapse: collapse; margin: 6px 0 10px; font-size: 9px; }
      th { text-align: left; font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 8px;
        letter-spacing: 0.14em; text-transform: uppercase; color: #6f6a5f; font-weight: 500;
        padding: 0 6px 4px 0; border-bottom: 1px solid #d6cfc1; }
      td { padding: 2px 6px 2px 0; border-bottom: 1px solid #e6e0d5; vertical-align: top; }
      tr { break-inside: avoid; page-break-inside: avoid; }
      .tx { display: block; font-size: 7.5px; color: #6f6a5f; margin-top: 1px; }
      /* A token contract is 42 characters and has to stay whole enough to be
         copied; the columns beside it keep their own width. */
      .contract { font-size: 7px; word-break: break-all; line-height: 1.25; }
      table th:nth-child(3), table td:nth-child(3) { width: 26%; }
      table td.num { white-space: nowrap; }
      .fill { break-inside: avoid; page-break-inside: avoid; }
      dl { margin: 0; }
      dl div { display: grid; grid-template-columns: 190px 1fr; gap: 10px; padding: 3px 0;
        border-bottom: 1px solid #e6e0d5; }
      dt { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 9px; color: #6f6a5f; }
      dd { margin: 0; min-height: 13px; border-bottom: 1px dotted #9a9388; }
      .fine { margin-top: 12px; padding-top: 8px; border-top: 1px solid #d6cfc1;
        font-size: 8.5px; color: #6f6a5f; break-inside: avoid; page-break-inside: avoid; }
      @media print { body { background: #fff; padding: 0; } }
    </style>
  </head>
  <body>
    ${letters}
  </body>
</html>`;
}

function formatAmount(value) {
  const number = Number(value || 0);
  if (!Number.isFinite(number)) {
    return "0";
  }
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 }).format(number);
}

function formatAddress(address) {
  if (!address || address.length <= 12) {
    return address || "";
  }
  return `${address.slice(0, 6)}...${address.slice(-4)}`;
}

// "5 wallets", "1 wallet": a count and its noun, and the word beside it that
// changes with the count. The same rule the server writes its sentences with,
// because a count written with a bracketed s reads as machine output.
function countText(value, noun, plural) {
  const number = Number(value) || 0;
  return `${number.toLocaleString()} ${number === 1 ? noun : plural || `${noun}s`}`;
}

function agreeText(value, singular, pluralForm) {
  return (Number(value) || 0) === 1 ? singular : pluralForm;
}

function titleCase(value) {
  return String(value || "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

// A token the decoder could not resolve arrives as a placeholder such as
// "TKN-000000". Quoting that to an exchange reads as machine output, so the
// symbol is printed only when it is a real one; otherwise the token's contract
// stands in, and when that is unknown too the gap is shown rather than filled.
function looksPlaceholderToken(value) {
  const text = String(value || "").trim();
  if (!text) {
    return true;
  }
  return /^TKN-\d+$/i.test(text) || /^(unknown|unnamed|token|n\/a|na|null|none|-+)$/i.test(text);
}

// A native row is the chain's own coin moving, not a token transfer. The symbol
// alone would read as a token called ETH, and the two are different claims about
// where the money went, so the line says which one it is.
function nativeMark(assetStandard) {
  const standard = String(assetStandard || "").toUpperCase();
  if (standard === "NATIVE") return " (native, the chain's own coin)";
  // One NFT is one unit, and "1 BSIDE left" reads as value that left. The case
  // file says which asset standard it is; the panel has to say it too.
  if (standard === "ERC721" || standard === "ERC1155") {
    return ` (an ${standard} token: one unit of a non-fungible asset, not a sum of money)`;
  }
  return "";
}

function tokenText(symbol, contract) {
  const value = String(symbol || "").trim();
  if (value && !looksPlaceholderToken(value)) {
    return escapeHtml(value);
  }
  const address = String(contract || "").trim();
  if (address) {
    return `<span class="contract">contract ${escapeHtml(address)}</span>`;
  }
  return "token (contract unknown)";
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function roleShort(role) {
  const value = String(role || "");
  if (value === "dispersal_hub") {
    return "DSP";
  }
  if (value === "collector_wallet") {
    return "COL";
  }
  if (value === "exchange_candidate") {
    return "EX";
  }
  if (value === "liquidity_pool_candidate") {
    return "LP";
  }
  if (value === "swap_router_candidate") {
    return "ROUTER";
  }
  return value.slice(0, 4).toUpperCase();
}

function bindNodeInteractions(selection, payload) {
  selection
    .on("mouseenter", (event, item) => showGraphPopup(event, item, payload))
    .on("mousemove", (event, item) => moveGraphPopup(event, item))
    .on("mouseleave", () => hideGraphPopup());
}

function showGraphPopup(event, item, payload) {
  if (!graphPopup) {
    return;
  }
  const report = payload.report || {};
  const metadata = payload.metadata || {};
  graphPopup.classList.remove("hidden");
  if (item.isBucket) {
    graphPopup.innerHTML = `
    <strong>Group of wallets</strong>
    <div class="popup-title">${escapeHtml(`${item.memberCount} wallets`)}</div>
    <div class="popup-line">${escapeHtml(item.sankeyNote || "")}</div>
    <div class="popup-meta">In: ${escapeHtml(formatAmount(item.total_in))}</div>
    <div class="popup-meta">Out: ${escapeHtml(formatAmount(item.total_out))}</div>
    <div class="popup-hint">Switch to Node Link to see each wallet</div>
  `;
    moveGraphPopup(event, item);
    return;
  }
  graphPopup.innerHTML = `
    <strong>${escapeHtml(
      item.isBucket ? "Group of wallets" : item.kind === "transaction" ? "Transaction" : "Wallet",
    )}</strong>
    <div class="popup-title">${escapeHtml(item.label || item.id)}</div>
    <div class="popup-subtitle">${escapeHtml(item.subtitle || item.detail || "")}</div>
    <div class="popup-line">${escapeHtml(item.report_hint || report.summary || "")}</div>
    <div class="popup-meta">Role: ${escapeHtml(item.role || "clue")}</div>
    <div class="popup-meta">Risk: ${Math.round((item.risk_score || 0) * 100)}%</div>
    <div class="popup-meta">Type: ${escapeHtml(item.kind || "wallet")}</div>
    <div class="popup-meta">Report: ${escapeHtml(report.title || "Investigation")}</div>
    <div class="popup-meta">Mode: ${escapeHtml(titleCase(metadata.analysis_profile || ""))}</div>
    <div class="popup-hint">${
      item.isBucket ? "Grouped by value: switch to Node Link to see each wallet" : "Click to open its neighbours"
    }</div>
  `;
  moveGraphPopup(event, item);
}

function moveGraphPopup(event) {
  if (!graphPopup) {
    return;
  }
  const bounds = chartFrame.getBoundingClientRect();
  const popupWidth = 260;
  const popupHeight = 200;
  const [xPoint, yPoint] = d3.pointer(event, chartFrame);
  const x = Math.min(bounds.width - popupWidth - 12, Math.max(12, xPoint + 16));
  const y = Math.min(bounds.height - popupHeight - 12, Math.max(12, yPoint + 16));
  graphPopup.style.left = `${x}px`;
  graphPopup.style.top = `${y}px`;
}

function hideGraphPopup() {
  if (!graphPopup) {
    return;
  }
  graphPopup.classList.add("hidden");
}

// A trace can run for a minute and a half, and the page used to sit on one
// unchanging word for all of it: nothing on screen said whether it had been four
// seconds or forty, so a working trace and a hung one looked the same. The pill
// now counts up while the request is in flight.
let elapsedTimer = null;

function startElapsed() {
  stopElapsed();
  const started = Date.now();
  elapsedTimer = window.setInterval(() => {
    const seconds = Math.round((Date.now() - started) / 1000);
    setStatus(`Tracing, ${seconds}s`);
  }, 1000);
}

function stopElapsed() {
  if (elapsedTimer) {
    window.clearInterval(elapsedTimer);
    elapsedTimer = null;
  }
}

function setStatus(text, isError = false) {
  // The header carries no idle badge: it appears only while something is
  // happening. An error is not "something happening" - it is a sentence the
  // buyer has to read, so it goes under the button they pressed instead of a
  // chip in the corner that on a phone appears before the explanation does.
  const show = Boolean(text) && !["Idle", "Ready"].includes(text) && !isError;
  statusPill.hidden = !show;
  statusPill.textContent = text;
  statusPill.classList.remove("error");
}

function setFormMessage(text) {
  const node = document.getElementById("form-message");
  if (!node) return;
  node.textContent = text || "";
  node.hidden = !text;
}

function setLoading(isLoading) {
  submitButton.disabled = isLoading;
  submitButton.textContent = isLoading ? "Analyzing" : "Analyze Flow";
  cancelButton.disabled = !isLoading;
}

function debounce(callback, delay) {
  let timeoutId;
  return (...args) => {
    window.clearTimeout(timeoutId);
    timeoutId = window.setTimeout(() => callback(...args), delay);
  };
}

/* -- owner usage panel ---------------------------------------------------
   The demo counts visits, analyses and signups, and those counts sit behind
   ADMIN_KEY. The header used to link nothing, so the only way to read them was
   curl. This panel takes the key, keeps it in this tab only, and reads the two
   admin endpoints with it. It is not a login: anyone without the key gets 403.
*/

// The owner numbers are Dhruv's own analytics view. The key field used to sit in
// the served HTML on a public page, where it read as unfinished to a lead who had
// just been pitched and advertised that there is an admin view worth guessing a
// key for. None of it ships now: it is built only when the page is asked for it,
// with ?owner=1 on the URL or Ctrl/Cmd + Shift + O.
const OWNER_KEY_STORAGE = "skelf.owner.key";
const OWNER_REQUESTED = new URLSearchParams(window.location.search).get("owner") === "1";
let ownerToggle = null;
let ownerPanel = null;
let ownerForm = null;
let ownerKey = null;
let ownerSubmit = null;
let ownerSignout = null;
let ownerStatus = null;
let ownerSummary = null;

function buildOwnerPanel() {
  if (ownerPanel) return;
  const topbar = document.querySelector(".topbar-right");
  const header = document.querySelector("header.topbar");
  if (!topbar || !header) return;

  ownerToggle = document.createElement("button");
  ownerToggle.type = "button";
  ownerToggle.id = "owner-toggle";
  ownerToggle.className = "owner-toggle";
  ownerToggle.setAttribute("aria-expanded", "false");
  ownerToggle.setAttribute("aria-controls", "owner-panel");
  ownerToggle.title = "Owner usage numbers";
  ownerToggle.innerHTML = "<span>Owner</span>";
  topbar.appendChild(ownerToggle);

  ownerPanel = document.createElement("section");
  ownerPanel.id = "owner-panel";
  ownerPanel.className = "owner-panel";
  ownerPanel.setAttribute("aria-label", "Owner usage numbers");
  ownerPanel.hidden = true;
  ownerPanel.innerHTML = `
      <form id="owner-form" class="owner-form">
        <label>
          <span>Owner key</span>
          <input id="owner-key" type="password" autocomplete="off" spellcheck="false" required />
        </label>
        <button type="submit" id="owner-submit">Show numbers</button>
        <button type="button" id="owner-signout" class="owner-secondary" hidden>Forget key</button>
      </form>
      <p id="owner-status" class="owner-status" hidden></p>
      <div id="owner-summary" class="owner-summary" hidden></div>`;
  header.after(ownerPanel);

  ownerForm = ownerPanel.querySelector("#owner-form");
  ownerKey = ownerPanel.querySelector("#owner-key");
  ownerSubmit = ownerPanel.querySelector("#owner-submit");
  ownerSignout = ownerPanel.querySelector("#owner-signout");
  ownerStatus = ownerPanel.querySelector("#owner-status");
  ownerSummary = ownerPanel.querySelector("#owner-summary");
  wireOwnerPanel();
}

function wireOwnerPanel() {

function readStoredOwnerKey() {
  try {
    return window.sessionStorage.getItem(OWNER_KEY_STORAGE) || "";
  } catch (error) {
    return "";
  }
}

function storeOwnerKey(value) {
  try {
    if (value) {
      window.sessionStorage.setItem(OWNER_KEY_STORAGE, value);
    } else {
      window.sessionStorage.removeItem(OWNER_KEY_STORAGE);
    }
  } catch (error) {
    /* private browsing: the key just will not survive a reload */
  }
}

function setOwnerStatus(text, isError = false) {
  if (!ownerStatus) {
    return;
  }
  ownerStatus.textContent = text;
  ownerStatus.classList.toggle("error", isError);
  ownerStatus.hidden = !text;
}

async function ownerFetch(path, key) {
  const response = await fetch(path, { headers: { Accept: "application/json", "x-admin-key": key } });
  if (response.status === 403) {
    throw new Error("That key was rejected.");
  }
  if (response.status === 404) {
    throw new Error("Usage tracking is switched off on this instance.");
  }
  if (!response.ok) {
    throw new Error(`The numbers did not load (HTTP ${response.status}).`);
  }
  return response;
}

function renderOwnerSummary(summary) {
  if (!ownerSummary) {
    return;
  }
  const figures = [
    ["Visits", summary.visits],
    ["Unique visitors", summary.unique_visitors],
    ["Analyses run", summary.analyses],
    ["Unique analysts", summary.unique_analysts],
    ["Updates signups", summary.signups],
  ];
  const tiles = figures
    .map(
      ([label, value]) => `
      <div class="owner-figure">
        <span class="owner-figure-value">${escapeHtml(String(value ?? 0))}</span>
        <span class="owner-figure-label">${escapeHtml(label)}</span>
      </div>`
    )
    .join("");

  const daily = Array.isArray(summary.daily) ? summary.daily : [];
  const byDay = new Map();
  for (const row of daily) {
    const day = String(row.day || "");
    if (!day) {
      continue;
    }
    if (!byDay.has(day)) {
      byDay.set(day, { visits: 0, analyses: 0 });
    }
    const bucket = byDay.get(day);
    if (row.event_type === "visit") {
      bucket.visits += Number(row.count) || 0;
    } else if (row.event_type === "analysis") {
      bucket.analyses += Number(row.count) || 0;
    }
  }
  const dailyRows = Array.from(byDay.entries())
    .sort((a, b) => (a[0] < b[0] ? 1 : -1))
    .slice(0, 14)
    .map(
      ([day, bucket]) => `
      <div class="owner-day">
        <span>${escapeHtml(day)}</span>
        <span>${bucket.visits} visit${bucket.visits === 1 ? "" : "s"}</span>
        <span>${bucket.analyses} analys${bucket.analyses === 1 ? "is" : "es"}</span>
      </div>`
    )
    .join("");

  ownerSummary.innerHTML = `
    <div class="owner-figures">${tiles}</div>
    <div class="owner-actions">
      <button type="button" id="owner-csv">Download signups CSV</button>
      <span class="owner-meta">Storage: ${escapeHtml(String(summary.backend || "unknown"))}</span>
    </div>
    ${dailyRows ? `<div class="owner-days">${dailyRows}</div>` : `<p class="owner-meta">No events in the last 14 days.</p>`}
  `;
  ownerSummary.hidden = false;

  const csvButton = document.querySelector("#owner-csv");
  if (csvButton) {
    csvButton.addEventListener("click", async () => {
      const key = readStoredOwnerKey();
      if (!key) {
        setOwnerStatus("Enter the key again to download.", true);
        return;
      }
      try {
        const response = await fetch("/api/signups?format=csv", { headers: { "x-admin-key": key } });
        if (!response.ok) {
          throw new Error("The signup list did not download.");
        }
        const blob = await response.blob();
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = "skelf-signups.csv";
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(link.href);
      } catch (error) {
        setOwnerStatus(error.message, true);
      }
    });
  }
}

async function loadOwnerNumbers(key) {
  setOwnerStatus("Loading...");
  ownerSubmit.disabled = true;
  try {
    const [summaryResponse, signupsResponse] = await Promise.all([
      ownerFetch("/api/analytics/summary", key),
      ownerFetch("/api/signups", key),
    ]);
    const summary = await summaryResponse.json();
    const signups = await signupsResponse.json().catch(() => ({}));
    if (typeof signups.count === "number") {
      summary.signups = signups.count;
    }
    storeOwnerKey(key);
    renderOwnerSummary(summary);
    ownerSignout.hidden = false;
    setOwnerStatus("");
  } catch (error) {
    ownerSummary.hidden = true;
    ownerSignout.hidden = true;
    setOwnerStatus(error.message, true);
  } finally {
    ownerSubmit.disabled = false;
  }
}

  ownerToggle.addEventListener("click", () => {
    const open = ownerPanel.hidden;
    ownerPanel.hidden = !open;
    ownerToggle.setAttribute("aria-expanded", String(open));
    if (open) {
      const stored = readStoredOwnerKey();
      if (stored) {
        ownerKey.value = stored;
        loadOwnerNumbers(stored);
      } else {
        ownerKey.focus();
      }
    }
  });

  ownerForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const key = ownerKey.value.trim();
    if (!key) {
      setOwnerStatus("Enter the owner key.", true);
      return;
    }
    loadOwnerNumbers(key);
  });

  ownerSignout.addEventListener("click", () => {
    storeOwnerKey("");
    ownerKey.value = "";
    ownerSummary.hidden = true;
    ownerSignout.hidden = true;
    setOwnerStatus("");
    ownerKey.focus();
  });
}

if (OWNER_REQUESTED) {
  buildOwnerPanel();
}

window.addEventListener("keydown", (event) => {
  const chord = (event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === "o";
  if (!chord) return;
  event.preventDefault();
  buildOwnerPanel();
  ownerPanel.hidden = false;
  ownerToggle.setAttribute("aria-expanded", "true");
  ownerKey.focus();
});

// A saved case can be opened by link, and a trace run before signing in is
// saved on return. Both run once the page is up; neither blocks the tracer.
openCaseFromUrl();
resumePendingCase();
