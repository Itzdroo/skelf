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
const tierInput = document.getElementById("request-tier");
const tierName = document.getElementById("request-tier-name");
const emailInput = document.getElementById("request-email");
const result = document.getElementById("request-result");

function chooseTier(tier) {
  if (!tier || !TIER_NAMES[tier]) return;
  if (tierInput) tierInput.value = tier;
  if (tierName) tierName.textContent = TIER_NAMES[tier];
  const panel = document.getElementById("request-beta");
  if (panel && panel.scrollIntoView) panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

document.querySelectorAll("[data-request-tier]").forEach((button) => {
  button.addEventListener("click", () => chooseTier(button.dataset.requestTier));
});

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
  const params = new URLSearchParams(window.location.search);
  chooseTier(params.get("tier"));
}

if (form) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    const body = {
      tier: tierInput ? tierInput.value : "case-pass",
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
