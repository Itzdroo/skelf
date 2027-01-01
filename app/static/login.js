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

// The button label per provider. A provider that is switched on but has no label
// here is one this page cannot start, so it is left out rather than guessed at.
const PROVIDER_LABELS = {
  github: "Continue with GitHub",
  google: "Continue with Google",
};

async function loadConfig() {
  const response = await fetch("/api/auth/config");
  if (!response.ok) return [];
  const config = await response.json();
  SUPABASE_URL = config.supabase_url || "";
  SUPABASE_KEY = config.supabase_anon_key || "";
  return Array.isArray(config.providers) ? config.providers : [];
}

function renderProviders(providers) {
  const box = document.getElementById("login-providers");
  const pending = document.getElementById("login-pending");
  if (!box) return;
  const usable = providers.filter((name) => PROVIDER_LABELS[name]);
  box.replaceChildren(
    ...usable.map((name) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "login-provider";
      button.textContent = PROVIDER_LABELS[name];
      button.addEventListener("click", () => {
        startProvider(name).catch(() => showError("Sign-in could not start. Try again."));
      });
      return button;
    }),
  );
  box.hidden = usable.length === 0;
  if (pending) pending.hidden = usable.length > 0;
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

async function startProvider(provider) {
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
  url.searchParams.set("provider", provider);
  url.searchParams.set("redirect_to", redirectTo);
  url.searchParams.set("code_challenge", challenge);
  url.searchParams.set("code_challenge_method", "s256");
  window.location.assign(url.toString());
}

async function finishPkce(code) {
  // The config has to be in hand before the exchange: called too early, the
  // token URL is built from an empty base and the exchange lands on our own
  // origin as a 404, which reads to the reader as a failed sign-in.
  if (!SUPABASE_URL || !SUPABASE_KEY) await loadConfig();
  if (!SUPABASE_URL || !SUPABASE_KEY) {
    showError("Sign-in is not configured on this deployment.");
    return;
  }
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

async function showSignedIn() {
  const panel = document.getElementById("login-signed-in");
  if (!panel) return false;
  const response = await fetch("/api/auth/me");
  const session = response.ok ? await response.json() : { signed_in: false };
  if (!session.signed_in) return false;
  const email = document.getElementById("login-email");
  if (email) email.textContent = session.email || "your account";
  panel.hidden = false;
  return true;
}

async function boot() {
  const providers = await loadConfig().catch(() => []);
  renderProviders(providers);
  const signedIn = await showSignedIn().catch(() => false);
  const signout = document.getElementById("signout");
  if (signout) {
    signout.addEventListener("click", async () => {
      await fetch("/api/auth/signout", { method: "POST" }).catch(() => {});
      window.location.assign("/");
    });
  }
  if (signedIn) {
    // A signed-in visitor has no business being offered Google and GitHub: the
    // page was doing both, which reads as if the sign-in had not worked. Take
    // them to the account page, and leave the sign-out button reachable for the
    // moment it takes.
    const box = document.getElementById("login-providers");
    if (box) box.replaceChildren();
    const pending = document.getElementById("login-pending");
    if (pending) pending.hidden = true;
    window.setTimeout(() => window.location.assign("/subscription"), 1500);
    return;
  }
  const code = new URLSearchParams(window.location.search).get("code");
  if (code) {
    await finishPkce(code).catch(() => showError("That sign-in did not complete. Try again."));
  }
}

boot().catch(() => showError("Sign-in could not start. Try again."));
