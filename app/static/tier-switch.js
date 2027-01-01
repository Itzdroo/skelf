// The beta switch: a paid tier is free while Skelf is early, in exchange for
// telling us who you are and what case you are on.
//
// The form is signed-in only, because the switch attaches to an account: the
// cap it lifts is counted per account, and an anonymous request would have
// nothing to lift. The email is read from the session and shown read-only, so
// the record and the account cannot disagree.

const TIER_NAMES = {
  "case-pass": "Case Pass",
  investigator: "Investigator",
  firm: "Firm",
};

const form = document.getElementById("tier-switch-form");
const status = document.getElementById("request-status");
const signIn = document.getElementById("request-signin");
const tierNote = document.getElementById("request-tier-note");
const emailInput = document.getElementById("request-email");
const result = document.getElementById("request-result");

function chosenTier() {
  const checked = document.querySelector('input[name="tier"]:checked');
  return checked ? checked.value : "case-pass";
}

function chooseTier(tier) {
  if (!tier) return;
  const radio = document.getElementById(`request-tier-${tier}`);
  if (radio) radio.checked = true;
  if (tierNote) tierNote.hidden = tier !== "free";
  const panel = document.getElementById("request-beta");
  if (panel && panel.scrollIntoView) panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

document.querySelectorAll("[data-request-tier]").forEach((button) => {
  button.addEventListener("click", () => chooseTier(button.dataset.requestTier));
});

// Free is on the list because it is a tier, but it is not something to ask for:
// the button stays disabled while it is chosen, so nobody submits a request for
// the tier they already have.
document.querySelectorAll('input[name="tier"]').forEach((radio) => {
  radio.addEventListener("change", () => {
    const free = chosenTier() === "free";
    if (tierNote) tierNote.hidden = !free;
    const submit = form ? form.querySelector("button[type=submit]") : null;
    if (submit) submit.disabled = free;
  });
});


// What the account holds has to be readable on the page, not only in the
// response: a person who submits and then reads "Your tier: Free" concludes the
// request did not work, whatever the response said.
function applyStanding(tier) {
  const standing = document.getElementById("standing-tier");
  const name = document.getElementById("standing-tier-name");
  const note = document.getElementById("standing-note");
  if (!tier) return;
  // The "you are here" marker belongs on the tier the account holds, not on
  // Free: two markers on one page contradict each other.
  document.querySelectorAll(".tier-row").forEach((row) => {
    row.classList.toggle("tier-row-current", row.dataset.tier === tier);
  });
  document.querySelectorAll("[data-here-for]").forEach((mark) => {
    mark.hidden = mark.dataset.hereFor !== tier;
  });
  if (standing) standing.hidden = false;
  if (name) name.textContent = `${TIER_NAMES[tier] || tier} (beta)`;
  if (note) {
    note.hidden = false;
    note.textContent =
      `Beta access: ${TIER_NAMES[tier] || tier}, free while Skelf is early, with no daily cap. ` +
      "Deeper passes, the signer read, exports and saved cases are still being built.";
  }
}

async function readStanding() {
  try {
    const response = await fetch("/api/tier-switch/me", { credentials: "same-origin" });
    if (!response.ok) return null;
    const body = await response.json();
    if (body && body.tier) applyStanding(body.tier);
    return body;
  } catch (error) {
    return null;
  }
}

async function whoAmI() {
  try {
    const response = await fetch("/api/auth/me", { credentials: "same-origin" });
    if (!response.ok) return null;
    const body = await response.json();
    return body && body.signed_in ? body : null;
  } catch (error) {
    return null;
  }
}

async function start() {
  const me = await whoAmI();
  if (!me) {
    if (status) status.hidden = true;
    if (signIn) signIn.hidden = false;
    return;
  }
  if (status) status.hidden = true;
  if (signIn) signIn.hidden = true;
  if (emailInput) emailInput.value = me.email || "";
  if (form) form.hidden = false;
  await readStanding();
  const params = new URLSearchParams(window.location.search);
  chooseTier(params.get("tier"));
}

if (form) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    const body = {
      tier: chosenTier(),
      name: (document.getElementById("request-name") || {}).value || "",
      organisation: (document.getElementById("request-organisation") || {}).value || "",
      case_note: (document.getElementById("request-case") || {}).value || "",
      consent: Boolean((document.getElementById("request-consent") || {}).checked),
    };
    try {
      const response = await fetch("/api/tier-switch", {
        method: "POST",
        credentials: "same-origin",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      });
      const payload = await response.json().catch(() => ({}));
      if (result) {
        result.hidden = false;
        if (response.ok) {
          applyStanding(body.tier);
          result.textContent =
            `Requested. ${TIER_NAMES[body.tier] || body.tier} beta access is on this account, and the three-a-day ` +
            `cap is lifted. It does not unlock deeper passes, the signer read, exports or saved cases yet, because ` +
            `none of those are built. We will email you at ${payload.email || "your address"}.`;
        } else {
          result.textContent = (payload.detail && payload.detail.message) || "That did not go through. Try again in a moment.";
        }
      }
    } catch (error) {
      if (result) {
        result.hidden = false;
        result.textContent = "That did not go through. Check the connection and try again.";
      }
    } finally {
      if (button) button.disabled = false;
    }
  });
}

start();
