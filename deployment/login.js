"use strict";
const form = document.getElementById("login");
const email = document.getElementById("email");
const password = document.getElementById("password");
const submit = document.getElementById("submit");
const message = document.getElementById("message");

const toggle = document.getElementById("switchMode");
let creating = false;
// Confirmation returns to the sign-in page. Never persist an implicit session.
if (typeof location !== "undefined" && (location.hash || location.search)) {
  history.replaceState(null, "", "/");
  message.textContent = "Sign in after confirming your email.";
}
function mode(create) {
  creating = create;
  password.value = "";
  password.autocomplete = creating ? "new-password" : "current-password";
  document.getElementById("formTitle").textContent = creating ? "Create account" : "Sign in";
  submit.textContent = creating ? "Create account →" : "Sign in →";
  toggle.textContent = creating ? "Back to sign in" : "Create account";
  message.textContent = creating ? "Use your own email. Confirm it before signing in." : "Supabase Auth · Confirmed accounts";
}
toggle.addEventListener("click", () => { if (!submit.disabled) mode(!creating); });

function post(url, body, headers, credentials) {
  return fetch(url, {
    method: "POST", headers: {"Content-Type": "application/json", ...headers},
    body: JSON.stringify(body), cache: "no-store", redirect: "error",
    referrerPolicy: "no-referrer", credentials, signal: AbortSignal.timeout(15000)
  });
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (submit.disabled) return;
  submit.disabled = true;
  message.textContent = "Signing in…";
  const auth = form.dataset.url + "/auth/v1/";
  const apikey = form.dataset.key;
  let token;
  try {
    if (creating) {
      message.textContent = "Requesting account…";
      const endpoint = auth + "signup?redirect_to=" + encodeURIComponent(window.location.origin + "/");
      const request = post(endpoint, {email:email.value.trim(),password:password.value}, {apikey}, "omit");
      password.value = "";
      const response = await request;
      if (!response.ok) {
        message.textContent = response.status === 429 ? "Email limit reached. Please try later."
          : "Could not register. Check the address and password, or contact the operator about email delivery.";
        return;
      }
      token = (await response.json()).access_token;
      mode(false);
      message.textContent = token ? "Account created. Sign in to open your workspace." :
        "Check your inbox for confirmation, then sign in. If already registered, sign in now.";
      return;
    }
    // Only Supabase receives the password. Discard refresh tokens entirely.
    const pending = post(auth + "token?grant_type=password",
      {email: email.value.trim(), password: password.value}, {apikey}, "omit");
    password.value = "";
    const response = await pending;
    if (!response.ok) {
      message.textContent = response.status === 400 || response.status === 401
        ? "Check your email and password, then try again."
        : "Supabase sign-in is unavailable. Please try again shortly.";
      return;
    }
    token = (await response.json()).access_token;
    if (typeof token !== "string" || !token) throw Error();
    message.textContent = "Checking workspace access…";
    const session = await post("/auth/session", {}, {Authorization: "Bearer " + token}, "same-origin");
    if (!session.ok) {
      message.textContent = session.status === 403
        ? "A confirmed, active account is required."
        : "Could not open a session. Please try again shortly.";
      return;
    }
    token = undefined;
    window.location.replace((await session.json()).operator ? "/operator" : "/workspace");
  } catch {
    message.textContent = "Could not reach the sign-in service. Please try again.";
  } finally {
    password.value = "";
    if (token && typeof token === "string") {
      // A rejected exchange must not leave a useful Supabase session behind.
      post(auth + "logout?scope=local", {}, {apikey, Authorization: "Bearer " + token}, "omit")
        .catch(() => {});
    }
    submit.disabled = false;
  }
});
window.addEventListener("pagehide", () => { password.value = ""; });
