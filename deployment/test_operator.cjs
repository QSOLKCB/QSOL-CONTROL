"use strict";
// Execute the actual scripts with the built-in test runner, no browser packages.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const url = "https://project.invalid";
const jwt = "fixture.access.token";
function launch(script, reply) {
  const events = {};
  const elements = {};
  for (const name of ["login", "email", "password", "submit", "message", "formTitle", "switchMode",
                       "subject", "keep", "state", "result", "connect", "oracle", "clear"]) {
    elements[name] = {
      value: "", textContent: "", disabled: false, dataset: {url, key: "public-key"},
      addEventListener(event, fn) { events[name + ":" + event] = fn; },
      focus() {},
    };
  }
  const calls = [];
  const locations = [];
  const context = {
    AbortSignal,
    document: {body: {dataset: {view: "fixture"}}, getElementById: id => elements[id]},
    window: {
      location: {origin: "https://edge.invalid", replace: value => locations.push(value), reload: () => locations.push("reload")},
      addEventListener(event, fn) { events[event] = fn; },
    },
    async fetch(target, options) {
      calls.push({target, options});
      const [status, value] = await reply(target);
      return {ok: status >= 200 && status < 300, status, json: async () => value};
    }
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, script), "utf8"), context);
  return {events, elements, calls, locations};
}

async function login(exchange) {
  const state = launch("login.js", target => target === "/auth/session" ? exchange :
    [200, {access_token: jwt, refresh_token: "unused"}]);
  state.elements.email.value = "user@example.invalid";
  state.elements.password.value = "fixture-password";
  await state.events["login:submit"]({preventDefault() {}});
  return state;
}

test("password goes only to Auth, exchange submits only the bearer", async () => {
  const {calls, elements, locations} = await login([200, {ok: true, operator:true}]);
  assert.equal(calls.length, 2);
  assert.equal(calls[0].target, url + "/auth/v1/token?grant_type=password");
  assert.equal(calls[0].options.credentials, "omit");
  assert.equal(calls[0].options.redirect, "error");
  assert.equal(calls[0].options.headers.apikey, "public-key");
  assert.equal(JSON.parse(calls[0].options.body).password, "fixture-password");
  assert.equal(elements.password.value, "");
  assert.equal(calls[1].target, "/auth/session");
  assert.equal(calls[1].options.headers.Authorization, "Bearer " + jwt);
  assert.equal(calls[1].options.body, "{}");
  assert.equal(calls[1].options.credentials, "same-origin");
  assert.deepEqual(locations, ["/operator"]);
  assert.ok(!JSON.stringify(calls).includes("unused"));
});

test("ineligible sign-in revokes the new session without exposing errors", async () => {
  const {calls, elements, locations} = await login([403, {message: "sensitive"}]);
  assert.equal(calls[2].target, url + "/auth/v1/logout?scope=local");
  assert.match(elements.message.textContent, /confirmed, active account/);
  assert.equal(elements.password.value, "");
  assert.deepEqual(locations, []);
});

test("inspection and query use cookie, sign-out clears and stops requests", async () => {
  const {events, calls, elements, locations} = launch("operator.js", () => [200, {ok: true, revoked: true}]);
  await events["connect:click"]();
  elements.subject.value = "fixture";
  await events["oracle:click"]();
  assert.equal(JSON.parse(calls[1].options.body).subject, "fixture");
  await events["clear:click"]();
  await events["connect:click"]();
  assert.deepEqual(calls.map(c => c.target), ["/v1/snapshot", "/v1/oracle/query", "/auth/logout"]);
  for (const {options} of calls) {
    assert.equal(options.credentials, "same-origin");
    assert.equal(options.headers.Authorization, undefined);
  }
  assert.equal(elements.result.textContent, "");
  assert.equal(elements.subject.value, "");
  assert.deepEqual(locations, ["/"]);
});

test("expired access returns to login and stale views cannot repaint", async () => {
  const state = launch("operator.js", target => target === "/auth/logout"
    ? [200, {revoked: true}] : [401, {}]);
  await state.events["connect:click"]();
  assert.deepEqual(state.locations, ["/"]);
  const other = launch("operator.js", () => [200, {ok: true, details: "private"}]);
  const pending = other.events["connect:click"]();
  other.events.pagehide();
  await pending;
  assert.equal(other.elements.result.textContent, "");
  other.events.pageshow({persisted: true});
  assert.deepEqual(other.locations, ["reload"]);
});

test("confirmed member reaches the workspace and operator saves are explicit",async () => {
  const member = await login([200,{ok:true,operator:false}]);
  assert.deepEqual(member.locations,["/workspace"]);
  const state = launch("operator.js",()=>[200,{ok:true}]);
  state.elements.keep.checked = true;
  await state.events["connect:click"]();
  assert.equal(JSON.parse(state.calls[0].options.body).save,true);
  assert.equal(state.calls[0].options.headers["X-Qsol-View"],"fixture");
});

test("account creation sends credentials only to Supabase and waits for confirmation", async () => {
  const {events, elements, calls, locations} = launch("login.js", () => [200,{id:"fixture"}]);
  events["switchMode:click"]();
  elements.email.value = "test@example.invalid";
  elements.password.value = "fixture-only";
  await events["login:submit"]({preventDefault() {}});
  assert.equal(calls.length,1);
  assert.equal(calls[0].target, url + "/auth/v1/signup?redirect_to=https%3A%2F%2Fedge.invalid%2F");
  assert.equal(calls[0].options.credentials,"omit");
  assert.equal(elements.password.value,"");
  assert.match(elements.message.textContent,/confirm/);
  assert.deepEqual(locations,[]);
});
