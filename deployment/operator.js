"use strict";
const subject = document.getElementById("subject");
const status = document.getElementById("state");
const output = document.getElementById("result");
const connect = document.getElementById("connect");
const query = document.getElementById("oracle");
const clear = document.getElementById("clear");
const keep = document.getElementById("keep");
let leaving = false;

function reset() {
  leaving = true;
  subject.value = "";
  output.textContent = "";
  status.textContent = "";
  connect.disabled = query.disabled = true;
}

function post(path, payload) {
  return fetch(path, {
    method: "POST", headers: {"Content-Type": "application/json", "X-Qsol-View": document.body.dataset.view},
    body: JSON.stringify(payload), credentials: "same-origin", cache: "no-store",
    redirect: "error", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(30000)
  });
}

async function signOut() {
  reset();
  clear.disabled = true;
  status.textContent = "SIGNING OUT";
  try {
    const response = await post("/auth/logout", {});
    if (!response.ok) throw Error();
    if (!(await response.json()).revoked) {
      status.textContent = "SIGNED OUT OF GATEWAY";
      output.textContent = "Supabase could not confirm session revocation. Close this tab.";
      return;
    }
    window.location.replace("/");
  } catch {
    clear.disabled = false;
    status.textContent = "SIGN-OUT FAILED";
    output.textContent = "Reconnect and retry sign out, or clear this site's cookies.";
  }
}

async function inspect(path, payload) {
  if (leaving || connect.disabled) return;
  connect.disabled = query.disabled = true;
  status.textContent = "CHECKING";
  output.textContent = "";
  try {
    const save = keep.checked;
    const response = await post(path, save ? {...payload, save} : payload);
    if (leaving) return;
    if (response.status === 401 || response.status === 403) return signOut();
    const body = await response.json();
    if (leaving) return;
    if (!response.ok) {
      status.textContent = "REQUEST FAILED";
      output.textContent = "Gateway response " + response.status + ". Please retry.";
      return;
    }
    output.textContent = JSON.stringify(body, null, 2);
    status.textContent = (body.ok ? "COMPLETE" : "PARTIAL / CHECK DETAILS") + (save ? " · SAVED" : "");
  } catch {
    if (!leaving) status.textContent = "GATEWAY UNAVAILABLE";
  } finally {
    if (!leaving) connect.disabled = query.disabled = false;
  }
}

connect.addEventListener("click", () => inspect("/v1/snapshot", {}));
query.addEventListener("click", () => {
  if (!subject.value.trim()) {
    status.textContent = "ENTER AN EXACT SUBJECT";
    subject.focus();
    return;
  }
  return inspect("/v1/oracle/query", {subject: subject.value});
});
clear.addEventListener("click", signOut);
window.addEventListener("pagehide", reset);
window.addEventListener("pageshow", event => {
  if (event.persisted) window.location.reload();
});
