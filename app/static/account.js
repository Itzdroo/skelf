// Who the reader is, as the header shows it.
//
// The session is an HttpOnly cookie, so the page cannot read it and has to ask.
// One small fetch per page load decides between "Sign in" and the account the
// reader is signed in as. A failed fetch leaves the plain "Sign in" link, which
// is the honest default: it costs a click, not a wrong claim.

const ACCOUNT_LINK_ID = "account-link";

function paintAccountLink(session) {
  const link = document.getElementById(ACCOUNT_LINK_ID);
  if (!link) return;
  if (session && session.signed_in) {
    link.textContent = session.email || "Signed in";
    link.title = session.email ? `Signed in as ${session.email}` : "Signed in";
    link.dataset.signedIn = "true";
  } else {
    link.textContent = "Sign in";
    link.removeAttribute("title");
    delete link.dataset.signedIn;
  }
  link.href = "/login";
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
