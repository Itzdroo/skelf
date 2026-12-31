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
  if (existing) return;
  const control = document.createElement("a");
  control.id = SIGNOUT_ID;
  control.className = "topbar-link";
  control.href = "/login";
  control.textContent = "Sign out";
  control.title = "Sign out on your account page";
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
