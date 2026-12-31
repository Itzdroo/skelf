// The settings page: who you are signed in as, and how the app looks.
//
// The session is an HttpOnly cookie, so the page asks /api/auth/me rather than
// reading it. A failed or absent session is not an error here: the page says
// nobody is signed in and points at the sign-in page, because tracing works
// without an account.

const PROVIDER_NAMES = { google: "Google", github: "GitHub" };

function providerName(raw) {
  const key = String(raw || "").toLowerCase();
  return PROVIDER_NAMES[key] || (key ? key.charAt(0).toUpperCase() + key.slice(1) : "");
}

function showSignedOut() {
  const status = document.getElementById("account-status");
  const facts = document.getElementById("account-facts");
  const note = document.getElementById("account-provider-note");
  const signedOut = document.getElementById("account-signed-out");
  const signOut = document.getElementById("account-signout");
  if (status) status.hidden = true;
  if (facts) facts.hidden = true;
  if (note) note.hidden = true;
  if (signOut) signOut.hidden = true;
  if (signedOut) signedOut.hidden = false;
}

function showSignedIn(session) {
  const status = document.getElementById("account-status");
  const facts = document.getElementById("account-facts");
  const note = document.getElementById("account-provider-note");
  const signedOut = document.getElementById("account-signed-out");
  const signOut = document.getElementById("account-signout");
  const email = document.getElementById("account-email");
  const provider = document.getElementById("account-provider");
  if (status) status.hidden = true;
  if (signedOut) signedOut.hidden = true;
  if (email) email.textContent = session.email || "Not reported by the provider";
  const name = providerName(session.provider);
  if (provider) {
    provider.textContent = name || "Not reported by the provider";
  }
  if (facts) facts.hidden = false;
  if (note) note.hidden = !name;
  if (signOut) signOut.hidden = false;
}

async function loadAccount() {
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

function paintThemeChoice() {
  const current = window.skelfTheme ? window.skelfTheme.current() : "editorial";
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    const chosen = button.dataset.themeChoice === current;
    button.setAttribute("aria-checked", chosen ? "true" : "false");
    button.classList.toggle("is-chosen", chosen);
  });
}

function wireThemeToggle() {
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    button.addEventListener("click", () => {
      if (window.skelfTheme) window.skelfTheme.set(button.dataset.themeChoice);
      paintThemeChoice();
    });
  });
  paintThemeChoice();
}

wireThemeToggle();
loadAccount();
