// The subscription page: which tier the account is on.
//
// There is no billing integration, so no account carries a paid tier. The page
// says that plainly instead of implying a purchase state that does not exist:
// the signed-in answer is Free, and the paid tiers are described as what they
// are, a conversation by email. Nothing here is gated and nothing charges.

const CURRENT_TIER = "free";

function markTier(tier) {
  document.querySelectorAll("[data-here-for]").forEach((mark) => {
    mark.hidden = mark.dataset.hereFor !== tier;
  });
  document.querySelectorAll(".tier-row").forEach((row) => {
    row.classList.toggle("tier-row-current", row.dataset.tier === tier);
  });
}

function showSignedIn(session) {
  const status = document.getElementById("standing-status");
  const tier = document.getElementById("standing-tier");
  const name = document.getElementById("standing-tier-name");
  const note = document.getElementById("standing-note");
  const signedOut = document.getElementById("standing-signed-out");
  if (status) status.hidden = true;
  if (signedOut) signedOut.hidden = true;
  if (tier) tier.hidden = false;
  if (note) note.hidden = false;
  if (name) name.textContent = CURRENT_TIER === "free" ? "Free" : CURRENT_TIER;
  markTier(CURRENT_TIER);
}

function showSignedOut() {
  const status = document.getElementById("standing-status");
  const tier = document.getElementById("standing-tier");
  const note = document.getElementById("standing-note");
  const signedOut = document.getElementById("standing-signed-out");
  if (status) status.hidden = true;
  if (tier) tier.hidden = true;
  if (note) note.hidden = true;
  if (signedOut) signedOut.hidden = false;
  markTier(null);
}

async function loadStanding() {
  try {
    const response = await fetch("/api/auth/me", { headers: { Accept: "application/json" } });
    if (!response.ok) {
      showSignedOut();
      return;
    }
    const session = await response.json();
    if (session && session.signed_in) showSignedIn(session);
    else showSignedOut();
  } catch (error) {
    showSignedOut();
  }
}

loadStanding();
