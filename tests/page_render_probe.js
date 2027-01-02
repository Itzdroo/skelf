// Render app.js's on-page report against a payload, without a browser.
//
// Everything that went wrong today went wrong on a surface no test covered, and
// the worst of them - a ReferenceError that blanked the whole report on the live
// site - passed both suites. This runs the page's own renderer against a stored
// payload inside a tolerant DOM shim, so a render that throws fails here instead
// of in front of a buyer.
const fs = require("fs");
const path = require("path");

const [appPath, payloadPath, caseRecordPath] = process.argv.slice(2);

function makeElement(tag) {
  const element = {
    tagName: String(tag || "div").toUpperCase(),
    children: [],
    attributes: {},
    style: {
      setProperty() {},
      removeProperty() {},
      getPropertyValue() {
        return "";
      },
    },
    dataset: {},
    className: "",
    id: "",
    textContent: "",
    innerHTML: "",
    value: "",
    title: "",
    hidden: false,
    disabled: false,
    files: [],
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains() {
        return false;
      },
    },
    appendChild(child) {
      this.children.push(child);
      return child;
    },
    append(...nodes) {
      for (const node of nodes) this.children.push(node);
    },
    prepend(...nodes) {
      this.children.unshift(...nodes);
    },
    insertBefore(child) {
      this.children.push(child);
      return child;
    },
    replaceChildren(...nodes) {
      this.children = nodes.filter(Boolean);
    },
    removeChild(child) {
      this.children = this.children.filter((c) => c !== child);
    },
    remove() {},
    setAttribute(name, value) {
      this.attributes[name] = String(value);
    },
    getAttribute(name) {
      return this.attributes[name] === undefined ? null : this.attributes[name];
    },
    removeAttribute(name) {
      delete this.attributes[name];
    },
    addEventListener() {},
    removeEventListener() {},
    querySelector(selector) {
      return elementForId(String(selector));
    },
    querySelectorAll() {
      return [];
    },
    closest() {
      return null;
    },
    focus() {},
    blur() {},
    scrollIntoView() {},
    getBoundingClientRect() {
      return { x: 0, y: 0, width: 100, height: 100, top: 0, left: 0, right: 100, bottom: 100 };
    },
    getContext() {
      return null;
    },
    setPointerCapture() {},
    releasePointerCapture() {},
  };
  element.firstChild = null;
  element.lastChild = null;
  element.parentElement = null;
  return element;
}

const byId = new Map();
function elementForId(id) {
  const key = String(id).replace(/^#/, "");
  if (!byId.has(key)) {
    const element = makeElement("div");
    element.id = key;
    byId.set(key, element);
  }
  return byId.get(key);
}

const document = {
  readyState: "complete",
  createElement: (tag) => makeElement(tag),
  createElementNS: (ns, tag) => makeElement(tag),
  createTextNode: (text) => ({ textContent: String(text), children: [] }),
  getElementById: (id) => elementForId(id),
  // Tolerant on purpose: the page's top-level wiring binds listeners to whatever
  // it finds, and a probe that returns null for those would fail at load on
  // elements that have nothing to do with the report.
  querySelector: (selector) => elementForId(String(selector)),
  querySelectorAll: () => [],
  addEventListener: () => {},
  body: makeElement("body"),
  documentElement: makeElement("html"),
  head: makeElement("head"),
};

// The page is handed one fetch implementation, so a saved-case probe swaps what
// it returns rather than replacing a global the page already captured.
let recordForFetch = null;
function probeFetch() {
  if (recordForFetch) {
    const body = recordForFetch;
    return Promise.resolve({
      ok: true,
      status: 200,
      json: async () => body,
      text: async () => JSON.stringify(body),
    });
  }
  return Promise.reject(new Error("no network in the render probe"));
}

const window = {
  addEventListener: () => {},
  removeEventListener: () => {},
  matchMedia: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  location: { search: "", href: "https://skelf.test/", pathname: "/", hash: "" },
  fetch: probeFetch,
  setTimeout: (fn) => 0,
  clearTimeout: () => {},
  requestAnimationFrame: () => 0,
  cancelAnimationFrame: () => {},
  navigator: { userAgent: "render-probe", clipboard: { writeText: async () => {} } },
  URL: { createObjectURL: () => "blob:probe", revokeObjectURL: () => {} },
  getComputedStyle: () => ({ getPropertyValue: () => "" }),
  innerWidth: 1440,
  innerHeight: 900,
  devicePixelRatio: 1,
};

// d3 draws the graph and has nothing to do with the report block. A permissive
// proxy satisfies the builder's calls so a saved case can be opened and read;
// nothing here asserts anything about the picture.
const chainable = new Proxy(function () {}, {
  get: (target, prop) => {
    if (prop === "then") return undefined;
    if (prop === "node") return () => makeElement("div");
    return chainable;
  },
  apply: () => chainable,
});
const numeric = (values) => (Array.isArray(values) ? values.filter((v) => typeof v === "number") : []);
const d3 = new Proxy(
  {
    max: (values) => (numeric(values).length ? Math.max(...numeric(values)) : 0),
    min: (values) => (numeric(values).length ? Math.min(...numeric(values)) : 0),
    sum: (values) => (Array.isArray(values) ? values.reduce((total, v) => total + (Number(v) || 0), 0) : 0),
    extent: () => [0, 0],
    range: (count) => Array.from({ length: Number(count) || 0 }, (_, index) => index),
    schemeTableau10: [],
    interpolateNumber: () => 0,
    curveBundle: chainable,
    curveMonotoneX: chainable,
  },
  { get: (target, prop) => (prop in target ? target[prop] : chainable) },
);

const source = fs.readFileSync(appPath, "utf8");
const factory = new Function(
  "window",
  "document",
  "navigator",
  "localStorage",
  "fetch",
  "URL",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "getComputedStyle",
  "d3",
  `${source}\n;return { renderPayload, renderReport, openCase };`,
);

let api;
try {
  api = factory(
    window,
    document,
    window.navigator,
    window.localStorage,
    window.fetch,
    window.URL,
    window.requestAnimationFrame,
    window.cancelAnimationFrame,
    window.getComputedStyle,
    d3,
  );
} catch (error) {
  process.stdout.write(JSON.stringify({ threw: "load", message: String(error && error.message) }));
  process.exit(0);
}

const payload = payloadPath ? JSON.parse(fs.readFileSync(payloadPath, "utf8")) : null;
const caseRecord = caseRecordPath ? JSON.parse(fs.readFileSync(caseRecordPath, "utf8")) : null;

function collect(node, out) {
  if (!node) return out;
  if (typeof node.textContent === "string" && node.textContent && !node.children.length) out.push(node.textContent);
  for (const child of node.children || []) collect(child, out);
  return out;
}

async function run() {
  if (caseRecord) {
    // A saved case opened the way the page opens it: the record comes back from
    // the API and the page decides what a re-run would read.
    recordForFetch = caseRecord;
    await api.openCase(caseRecord.case_id || "case-probe");
    return;
  }
  // renderReport, not renderPayload: the graph needs d3, and the report block is
  // the part a buyer reads and the part that broke.
  if (typeof api.renderReport === "function") api.renderReport(payload);
  else api.renderPayload(payload);
}

run().then(() => {
  const panel = elementForId("report-panel");
  const texts = collect(panel, []);
  const status = elementForId("status-pill");
  process.stdout.write(
    JSON.stringify({
      threw: null,
      panelText: texts.join(" | ").slice(0, 4000),
      textCount: texts.length,
      statusText: String(status.textContent || ""),
      form: {
        target: elementForId("target").value,
        from: elementForId("from-block").value,
        to: elementForId("to-block").value,
      },
    }),
  );
}).catch((error) => {
  process.stdout.write(JSON.stringify({ threw: "render", message: String(error && error.message), stack: String(error && error.stack).slice(0, 400) }));
  process.exit(0);
});
