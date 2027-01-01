// Who the reader is, as the header shows it.
//
// The session is an HttpOnly cookie, so the page cannot read it and has to ask.
// One small fetch per page load decides between "Sign in" and the account the
// reader is signed in as. A failed fetch leaves the plain "Sign in" link, which
// is the honest default: it costs a click, not a wrong claim.

const ACCOUNT_LINK_ID = "account-link";
const SIGNOUT_ID = "account-signout";

// The header can say who you are, but it holds no sign-out of its own: that
// button lives on /login. So a signed-in reader gets a control beside the
// address that goes there, rather than an address that looks like a label.

function paintSignOutLink(link, signedIn) {
  const existing = document.getElementById(SIGNOUT_ID);
  if (!signedIn) {
    if (existing) existing.remove();
    return;
  }
  // Only a control this function installed counts as installed. Settings
  // server-renders a plain link with the same id, so returning on any element
  // with that id left settings with the /login link that does not sign anybody
  // out - the header bug fixed where it was noticed instead of where it lives.
  if (existing && existing.dataset.signoutInstalled === "true") return;
  if (existing) existing.remove();
  // A control, not a link to /login. The link pointed at a page that shows the
  // real sign-out and then redirects a signed-in visitor to /subscription, so
  // clicking "Sign out" in the header landed them on their subscription page,
  // still signed in. This posts the same endpoint /login's button does.
  const control = document.createElement("button");
  control.type = "button";
  control.id = SIGNOUT_ID;
  control.dataset.signoutInstalled = "true";
  control.className = "topbar-link topbar-button";
  control.textContent = "Sign out";
  control.title = "Sign out of this account";
  control.addEventListener("click", async () => {
    control.disabled = true;
    await fetch("/api/auth/signout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    window.location.assign("/");
  });
  link.after(control);
}

function paintAccountLink(session) {
  const link = document.getElementById(ACCOUNT_LINK_ID);
  if (!link) return;
  const signedIn = Boolean(session && session.signed_in);
  if (signedIn) {
    link.textContent = session.email || "Signed in";
    link.title = session.email ? `Signed in as ${session.email}` : "Signed in";
    link.dataset.signedIn = "true";
  } else {
    link.textContent = "Sign in";
    link.removeAttribute("title");
    delete link.dataset.signedIn;
  }
  link.href = "/login";
  // The header is a loading state until this runs, so it never shows a signed-out
  // control to someone who is signed in: a slow connection used to read "Sign in"
  // for a second on every page load.
  link.removeAttribute("aria-busy");
  paintSignOutLink(link, signedIn);
}

async function refreshAccountLink() {
  try {
    const response = await fetch("/api/auth/me", { headers: { Accept: "application/json" } });
    const body = response.ok ? await response.json() : { signed_in: false };
    paintAccountLink(body);
    return body;
  } catch {
    paintAccountLink(null);
    return { signed_in: false };
  }
}

// The trace result needs the answer too, to know whether to offer saving the
// case. Exposing the same promise means one fetch, not two.
const ready = refreshAccountLink();
window.skelfAccount = {
  ready,
  signedIn: () => ready.then((session) => Boolean(session && session.signed_in)),
  refresh: refreshAccountLink,
};

// The account's cases, on the settings page. A case belongs to the account that
// saved it, so this asks for the caller's list and nothing else.

/**
 * Where a judgement goes.
 *
 * Nothing recorded what a case turned out to be until tonight, which is why the
 * model can only learn from public post-mortems: every case worked in this tool
 * produced data and labelled none of it. This is the smallest place a person can
 * put that judgement and see that it was kept.
 */
function outcomeForm(item) {
  const wrapper = document.createElement("details");
  wrapper.className = "case-outcome";
  const summary = document.createElement("summary");
  summary.textContent = item.verdict
    ? `Outcome: ${item.verdict} (change it)`
    : "Record what this case turned out to be";
  wrapper.append(summary);

  const verdict = document.createElement("select");
  verdict.className = "case-outcome-verdict";
  for (const [value, label] of [["solved", "Solved"], ["inconclusive", "Inconclusive"]]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    verdict.append(option);
  }

  const attacker = document.createElement("input");
  attacker.type = "text";
  attacker.placeholder = "Attacker wallets, comma separated";
  attacker.className = "case-outcome-attacker";

  const cleared = document.createElement("input");
  cleared.type = "text";
  cleared.placeholder = "Wallets the tool flagged that you cleared";
  cleared.className = "case-outcome-cleared";

  const notes = document.createElement("textarea");
  notes.rows = 2;
  notes.placeholder = "What happened, in a sentence";
  notes.className = "case-outcome-notes";

  const save = document.createElement("button");
  save.type = "button";
  save.className = "case-outcome-save";
  save.textContent = "Save the outcome";

  const status = document.createElement("span");
  status.className = "case-outcome-status";

  const split = (text) =>
    String(text || "")
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);

  save.addEventListener("click", async () => {
    save.disabled = true;
    status.textContent = "Saving...";
    try {
      const response = await fetch(`/api/cases/${encodeURIComponent(item.case_id)}/outcome`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({
          verdict: verdict.value,
          attacker_wallets: split(attacker.value),
          cleared_wallets: split(cleared.value),
          notes: notes.value.trim() || null,
        }),
      });
      if (!response.ok) {
        status.textContent = `Not saved (${response.status}).`;
        save.disabled = false;
        return;
      }
      const record = await response.json();
      status.textContent = `Recorded: ${record.verdict}, ${(record.attacker_wallets || []).length} attacker wallet(s).`;
      summary.textContent = `Outcome: ${record.verdict}`;
    } catch (error) {
      status.textContent = "Not saved: the connection failed.";
      save.disabled = false;
    }
  });

  const fields = document.createElement("div");
  fields.className = "case-outcome-fields";
  fields.append(verdict, attacker, cleared, notes, save, status);
  wrapper.append(fields);

  // What was recorded before is what the form has to show. It used to open
  // blank every time, so a judgement that had saved looked lost - which is the
  // difference between recording a case and appearing to.
  let loaded = false;
  wrapper.addEventListener("toggle", async () => {
    if (!wrapper.open || loaded) return;
    loaded = true;
    try {
      const response = await fetch(`/api/cases/${encodeURIComponent(item.case_id)}`, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });
      if (!response.ok) return;
      const record = await response.json();
      const outcome = record.outcome;
      if (!outcome) return;
      verdict.value = outcome.verdict || "inconclusive";
      attacker.value = (outcome.attacker_wallets || []).join(", ");
      cleared.value = (outcome.cleared_wallets || []).join(", ");
      notes.value = outcome.notes || "";
      status.textContent = outcome.recorded_at
        ? `Recorded ${new Date(outcome.recorded_at).toLocaleString()}.`
        : "";
    } catch (error) {
      // A case that cannot be read keeps the empty form rather than a wrong one.
    }
  });
  return wrapper;
}

async function paintCases(session) {
  const list = document.getElementById("case-list");
  const empty = document.getElementById("cases-empty");
  const signedOut = document.getElementById("cases-signed-out");
  if (!list || !empty || !signedOut) return;
  if (!session || !session.signed_in) {
    list.hidden = true;
    empty.hidden = true;
    signedOut.hidden = false;
    return;
  }
  signedOut.hidden = true;
  let cases = [];
  try {
    const response = await fetch("/api/cases", { headers: { Accept: "application/json" } });
    if (response.ok) cases = await response.json();
  } catch {
    cases = [];
  }
  list.replaceChildren();
  if (!cases.length) {
    list.hidden = true;
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  list.hidden = false;
  for (const item of cases) {
    const row = document.createElement("li");
    row.className = "case-row";
    const when = new Date(item.created_at * 1000).toLocaleDateString(undefined, {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
    const open = document.createElement("a");
    open.className = "case-open";
    open.href = `/?case=${encodeURIComponent(item.case_id)}`;
    open.textContent = item.name;
    const facts = document.createElement("span");
    facts.className = "case-facts";
    facts.textContent = `${item.chain} · ${item.target} · ${when}${item.verdict ? ` · ${item.verdict}` : ""}`;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "case-delete";
    remove.textContent = "Delete";
    remove.addEventListener("click", async () => {
      remove.disabled = true;
      const response = await fetch(`/api/cases/${encodeURIComponent(item.case_id)}`, { method: "DELETE" });
      if (response.ok) {
        row.remove();
        if (!list.children.length) {
          list.hidden = true;
          empty.hidden = false;
        }
      } else {
        remove.disabled = false;
      }
    });
    row.append(open, facts, remove);
    row.append(outcomeForm(item));
    list.append(row);
  }
}

ready.then((session) => paintCases(session));
