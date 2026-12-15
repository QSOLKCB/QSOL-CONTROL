"use strict";
const el = id => document.getElementById(id);
const view = document.body.dataset.view;
let version, savedNotes, events = [], operator = false, busy = false, closed = false;
const when = date => new Date(date).toLocaleString();
const bytes = text => new TextEncoder().encode(text).length;
const errors = {
  revision_conflict: "Saved notes changed elsewhere. Copy your draft before reloading the saved copy.",
  session_changed: "Your session changed in another tab. Reload this page before continuing.",
  record_limit: "Delete a saved inspection before saving another.",
  archive_limit: "Your archive has reached its storage limit.",
  slow_down: "Wait five seconds between messages.",
  daily_limit: "Daily operation limit reached. Try again later.",
  invalid_or_damaged_ark: "Recovery failed. Check the package and its checksum.",
  invalid_request: "Check your input and its size.",
  not_found: "This item is no longer available. Refresh the list."
};
function notice(text, error=false) {
  el("notice").className = error ? "error" : "";
  el("notice").textContent = text;
}
function clearPrivate() {
  closed = true;
  document.querySelector("main").replaceChildren();
  version = savedNotes = undefined;
  events = [];
}
async function run(task) {
  if (busy || closed) return;
  busy = true;
  document.querySelector("main").inert = true;
  notice("Working…");
  try {
    const message = await task();
    if (!closed) notice(message || "Up to date.");
  } catch (error) {
    if (!closed) notice(errors[error.message] || "Request failed. Check the saved state before retrying.", true);
  } finally {
    if (!closed) document.querySelector("main").inert = false;
    busy = false;
  }
}
function bind(id, task) { el(id).onclick = () => run(task); }
async function post(path, body) {
  const response = await fetch(path, {
    method:"POST", headers:{"Content-Type":"application/json", "X-Qsol-View":view},
    body:JSON.stringify(body), credentials:"same-origin", cache:"no-store", redirect:"error",
    referrerPolicy:"no-referrer", signal:AbortSignal.timeout(35000)
  });
  const value = await response.json();
  if (closed) throw Error();
  if (response.status === 401 || response.status === 403) {
    clearPrivate();
    location.replace(response.status === 401 ? "/" : "/workspace");
    throw Error();
  }
  if (!response.ok || !value.ok) throw Error(value.error || "unavailable");
  return value;
}
const workspace = (action, fields={}) => post("/v1/workspace", {action,...fields});
const room = (action, fields={}) => post("/v1/room", {action,...fields});
function download(data, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([data], {type:"application/octet-stream"}));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
function show(id, value) {
  el(id).hidden = false;
  el(id).textContent = JSON.stringify(value,null,2);
}
function row(parent, title, info, actions={}, message="") {
  const item = document.createElement("article");
  item.className = "item";
  const text = document.createElement("div");
  for (const [tag, value] of [["strong",title],["small",info],["p",message]]) {
    if (!value) continue;
    const line = document.createElement(tag);
    line.textContent = value;
    text.append(line);
  }
  item.append(text);
  const controls = document.createElement("div");
  controls.className = "actions";
  for (const [label, action] of Object.entries(actions)) {
    const button = document.createElement("button");
    button.className = "muted";
    button.textContent = label;
    button.onclick = () => run(action);
    controls.append(button);
  }
  item.append(controls);
  el(parent).append(item);
}
function meter() {
  const size = bytes(el("notes").value);
  el("revision").textContent = "Revision " + version + " · " + size + " / 8192 bytes" +
    (savedNotes !== el("notes").value ? " · Unsaved changes" : "");
  el("save").disabled = size > 8192 || savedNotes === el("notes").value;
}
function membership(joined) {
  el("join").hidden = joined;
  el("join").disabled = false;
  el("chat").hidden = !joined;
  el("messages").replaceChildren();
  if (!joined) el("draft").value = "";
}
async function messages() {
  const feed = await room("read");
  const list = el("messages");
  list.textContent = feed.messages.length ? "" : "No messages yet.";
  for (const m of feed.messages) {
    const actions = {};
    if (operator || m.mine) actions.Remove = async () => {
      if (!confirm("Remove this message from the room?")) return;
      await room("remove",{id:m.id});
      await messages();
      return "Message removed.";
    };
    row("messages", m.kind.toUpperCase() + " / " + m.alias.slice(0,12) + (m.mine ? " · You" : ""),
        when(m.sent), actions, m.body);
  }
  list.scrollTop = list.scrollHeight;
}
async function historyPage(before) {
  const response = await workspace("history",before ? {before} : {});
  events = response.events;
  el("events").textContent = events.length ? "" : "No events on this page.";
  el("older").disabled = events.length !== 50;
  el("download").disabled = !events.length;
  for (const item of events)
    row("events",item.operation + " · " + item.outcome,when(item.occurred) + " · " + item.trace);
}
async function archive(action, fields) {
  const result = await post("/v1/arks",{action,...fields});
  if (action === "export") {
    const data = Uint8Array.from(atob(result.payload), c => c.charCodeAt(0));
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
    if (closed || Array.from(digest,n=>n.toString(16).padStart(2,"0")).join("") !== result.sha256)
      throw Error("invalid_or_damaged_ark");
    download(data, result.sha256 + ".qark");
    delete result.payload;
  }
  show("proof", result);
  if (action === "checkpoint" || action === "import") renderPrivate(await workspace("read"));
  return "Native recovery verified · " + result.object_count + " objects · fresh target.";
}
function renderPrivate(w) {
  el("records").replaceChildren();
  el("arks").replaceChildren();
  el("savedCount").textContent = w.records.length + " / 20";
  el("capacity").textContent = w.arks.length + " / 32 · " +
    w.arks.reduce((total,a)=>total+a.bytes,0).toLocaleString() + " / 8,388,608 bytes";
  el("usage").textContent = "Whole PostgreSQL database · " +
    (w.database_bytes / 1048576).toFixed(2) + " MiB including system data. Billing may differ.";
  for (const r of w.records) row("records",r.kind,when(r.saved)+" · "+r.bytes+" bytes",{
    Open:async () => show("details",(await workspace("open",{id:r.id})).details),
    Delete:async () => {
      if (!confirm("Delete this saved result? Its audit history will remain.")) return;
      await workspace("delete",{id:r.id});
      el("details").hidden = true;
      el("details").textContent = "";
      renderPrivate(await workspace("read"));
      return "Result deleted.";
    }
  });
  for (const a of w.arks) row("arks",a.ref,when(a.saved)+" · "+a.bytes+" bytes · SHA-256 "+a.sha256,{
    "Test restore":() => archive("restore",{ref:a.ref}),
    Download:() => archive("export",{ref:a.ref})
  });
}
async function load() {
  const w = await workspace("read");
  operator = w.operator;
  for (const id of ["inspect","saved","archive","arklink"]) el(id).hidden = !operator;
  el("identity").textContent = "QSOL-IMC / " + (operator ? "OPERATOR" : "MEMBER");
  el("alias").textContent = "Public alias · " + w.alias.slice(0,12);
  savedNotes = el("notes").value = w.notes;
  version = w.revision;
  el("notes").disabled = false;
  meter();
  membership(w.joined);
  if (operator) renderPrivate(w);
  if (w.joined) await messages();
  await historyPage();
  return "Connected · Notes stay private. Share only through the meeting room.";
}
el("notes").oninput = meter;
bind("save", async () => {
  const notes = el("notes").value;
  const w = await workspace("save",{revision:version,notes});
  version = w.revision;
  savedNotes = notes;
  meter();
  return "Saved revision " + version + ".";
});
bind("reload", async () => {
  if (savedNotes !== undefined && savedNotes !== el("notes").value && !confirm("Discard your draft?")) return;
  return load();
});
bind("join", async () => { await room("join"); membership(true); await messages(); return "You joined the room."; });
bind("leave", async () => { await room("leave"); membership(false); return "You left the room."; });
bind("read", messages);
bind("send", async () => {
  const body = el("draft").value.trim();
  if (!body) return "Write a message first.";
  await room("post",{body,kind:el("kind").value});
  el("draft").value = "";
  await messages();
  return "Posted to the shared room.";
});
bind("latest", () => historyPage());
bind("older", () => historyPage(events.at(-1).cursor));
bind("download", () => download(JSON.stringify(events,null,2),"qsol-history.json"));
bind("checkpoint", () => savedNotes === el("notes").value
  ? archive("checkpoint",{revision:version}) : "Save the current draft before archiving.");
bind("upload", async () => {
  const file = el("file").files[0];
  if (!file || !file.size || file.size > 1048576) return "Choose a .qark package up to 1 MiB.";
  const data = new Uint8Array(await file.arrayBuffer());
  let value = "";
  for (let i=0;i<data.length;i+=8192) value += String.fromCharCode(...data.subarray(i,i+8192));
  return archive("import",{payload:btoa(value)});
});
el("logout").onclick = async () => {
  el("logout").disabled = true;
  try {
    const result = await post("/auth/logout",{});
    clearPrivate();
    if (!result.revoked) alert("Gateway signed out. Supabase revocation could not be confirmed.");
    location.replace("/");
  } catch {
    if (!closed) {
      el("logout").disabled = false;
      notice("Sign-out failed. Please retry or clear this site's cookies.",true);
    }
  }
};
window.addEventListener("pagehide", clearPrivate);
window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
run(load);
