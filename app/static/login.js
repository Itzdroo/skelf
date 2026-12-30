// Sign-in through Supabase's third-party providers.
//
// The tokens Supabase hands back are posted straight to our own endpoint, which
// turns them into one HttpOnly cookie. Nothing is kept in localStorage: the
// privacy page says the only cookie we set is the session one, and this keeps
// that sentence true.

// Fetched rather than baked into the page: one source of truth for the public
// key, and a deployment without it can say so instead of showing a dead button.
let SUPABASE_URL = "";
let SUPABASE_KEY = "";

async function loadConfig() {
  const response = await fetch("/api/auth/config");
  if (!response.ok) return;
  const config = await response.json();
  SUPABASE_URL = config.supabase_url || "";
  SUPABASE_KEY = config.supabase_anon_key || "";
}
const errorNode = document.getElementById("login-error");

function showError(message) {
  if (!errorNode) return;
  errorNode.textContent = message;
  errorNode.hidden = false;
}

function base64url(bytes) {
  return btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function randomString(length = 64) {
  const bytes = new Uint8Array(length);
  crypto.getRandomValues(bytes);
  return base64url(bytes).slice(0, length);
}

async function challengeFor(verifier) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(digest);
}

async function startGithub() {
  if (!SUPABASE_URL || !SUPABASE_KEY) await loadConfig();
  if (!SUPABASE_URL || !SUPABASE_KEY) {
    showError("Sign-in is not configured on this deployment.");
    return;
  }
  const verifier = randomString(64);
  const challenge = await challengeFor(verifier);
  sessionStorage.setItem("skelf_pkce_verifier", verifier);
  const redirectTo = `${window.location.origin}/login?flow=pkce`;
  const url = new URL(`${SUPABASE_URL}/auth/v1/authorize`);
  url.searchParams.set("provider", "github");
  url.searchParams.set("redirect_to", redirectTo);
  url.searchParams.set("code_challenge", challenge);
  url.searchParams.set("code_challenge_method", "s256");
  window.location.assign(url.toString());
}

async function finishPkce(code) {
  const verifier = sessionStorage.getItem("skelf_pkce_verifier");
  if (!verifier) {
    showError("That sign-in link expired. Try again.");
    return;
  }
  const response = await fetch(`${SUPABASE_URL}/auth/v1/token?grant_type=pkce`, {
    method: "POST",
    headers: { "Content-Type": "application/json", apikey: SUPABASE_KEY },
    body: JSON.stringify({ auth_code: code, code_verifier: verifier }),
  });
  if (!response.ok) {
    showError("That sign-in did not complete. Try again.");
    return;
  }
  const payload = await response.json();
  sessionStorage.removeItem("skelf_pkce_verifier");
  const stored = await fetch("/api/auth/session", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: payload.refresh_token }),
  });
  if (!stored.ok) {
    showError("That sign-in did not complete. Try again.");
    return;
  }
  window.location.assign("/");
}

document.getElementById("github-signin")?.addEventListener("click", () => {
  startGithub().catch(() => showError("Sign-in could not start. Try again."));
});

loadConfig().catch(() => showError("Sign-in is not configured on this deployment."));

const params = new URLSearchParams(window.location.search);
const code = params.get("code");
if (code) {
  finishPkce(code).catch(() => showError("That sign-in did not complete. Try again."));
}
