"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("web/static/printer.js", "utf8");
const template = fs.readFileSync("web/templates/printer.html", "utf8");
const tick = () => new Promise(resolve => setImmediate(resolve));

// Minimal DOM for the real printer script; all requests stay inside this fixture.
function element(id) {
  const listeners = {};
  return {
    id, value: "", textContent: "", children: [], dataset: {}, style: {}, classList: {add(){}, remove(){}, toggle(){}},
    setAttribute(k, v) { this[k] = String(v); }, removeAttribute(k) { delete this[k]; },
    addEventListener(k, fn) { (listeners[k] ??= []).push(fn); },
    async fire(type = "click") {
      for (const fn of listeners[type] || []) await fn({target: this});
      await tick();
    },
    querySelector: () => null, querySelectorAll: () => [], focus() {}, checkValidity: () => true,
    append(...nodes) { this.children.push(...nodes); }, replaceChildren(...nodes) { this.children = nodes; }
  };
}

async function workspace(search = "", {delay, failApply} = {}) {
  const ids = Object.fromEntries([...template.matchAll(/ id="([^"]+)"/g)].map(([, k]) => [k, element(k)]));
  const rows = [
    {profile_id:"a", label:"425", revision:3, enabled:true, verified:true, station:"cell", camera_key:"wrist"},
    {profile_id:"b", label:"450 <img>", revision:1, enabled:false, verified:false, read_only:true},
    {profile_id:"c", label:"New", revision:1, enabled:true, verified:false, station:"cell", camera_key:"wrist"}
  ];
  let active = "a", release;
  const requests = [];
  const document = {getElementById: id => ids[id], createElement: () => element(), createTextNode: String,
    querySelectorAll: () => []};
  const location = {search, href: "https://test.invalid/printer" + search};
  const window = {location, confirm: () => true, history:{replaceState(){}}};
  const context = vm.createContext({URL, URLSearchParams, document, location, window,
    async fetch(url, options) {
      const body = options.body && JSON.parse(options.body);
      requests.push({url, body, headers: options.headers});
      const success = data => ({ok:true, json:async () => structuredClone(data)});
      if (url === "/api/printer/fleet") {
        if (body && failApply) return {ok:false, json:async () => ({detail:"Assignment refused"})};
        if (body) active = body.profile_id;
        return success({active_profile_id:active, available_printers:rows, selected_printer:rows.find(p => p.profile_id === active)});
      }
      if (url === "/api/printer/fleet/instances") {
        if (!body.profile_id) rows.push({profile_id:"d", label:body.label, enabled:true, revision:1, verified:false});
        return success({ok:true, profile_id:body.profile_id || "d"});
      }
      if (url.endsWith("/observe")) return success({ok:true, profile_id:"b", state:"IDLE"});
      const row = rows.find(p => p.profile_id === active);
      if (delay && url.startsWith(delay)) await new Promise(resolve => {release = resolve;});
      return success({ok:true, selected_printer:row, connection:{host:"host-" + active, serial:"SN-" + active}, profile:{}});
    }});
  vm.runInContext(source, context);
  await tick();
  return {ids, context, requests, tab:id => ids["fleet-tabs"].children.find(t => t.dataset.profileId === id),
    release: () => release()};
}

test("observer link loads only the fleet; observation is explicit, with no output switch", async () => {
  const {ids, requests, tab, context} = await workspace("?profile_id=b");
  assert.deepEqual(requests.map(r => r.url), ["/api/printer/fleet"]);
  assert.equal(tab("b")["aria-selected"], "true");
  assert.match(tab("b").textContent, /450 <img>/);
  assert.match(ids["fleet-target"].textContent, /425/);
  assert.ok(ids["printer-console"].hidden && ids["btn-printer-fleet-save"].disabled);
  await context.saveFleetSelection();
  await context.saveConnection();
  await assert.rejects(context.refreshStatus("live"));
  assert.equal(requests.length, 1);
  await ids["fleet-observers"].children[0].children[1].fire();
  assert.equal(requests[1].url, "/api/printer/fleet/b/observe");
  assert.equal(requests[1].headers["X-Printer-Id"], undefined);
});

test("no fallback from a missing profile link", async () => {
  const {ids, requests} = await workspace("?profile_id=missing");
  assert.equal(requests.length, 1);
  assert.ok(ids["printer-console"].hidden && ids["btn-printer-fleet-save"].disabled);
});

test("selecting a tab invalidates an in-flight connection before status or video", async () => {
  const {ids, requests, tab, release} = await workspace("", {delay:"/api/printer/connection"});
  await tab("c").fire();
  release();
  await tick();
  assert.deepEqual(requests.map(r => r.url), ["/api/printer/fleet", "/api/printer/connection"]);
  assert.equal(ids["printer-connection-host-input"].value, "");
  assert.ok(ids["btn-printer-status-live"].disabled && !ids["btn-printer-fleet-save"].disabled);
});

test("Apply loads only the requested target, restores controls and keeps unverified publication blocked", async () => {
  const {ids, requests, context} = await workspace("?profile_id=c");
  await context.saveFleetSelection();
  assert.equal(requests[1].body.profile_id, "c");
  assert.ok(requests.slice(2).every(r => r.headers["X-Printer-Id"] === "c"));
  assert.equal(ids["printer-connection-host-input"].value, "host-c");
  assert.ok(!ids["printer-console"].hidden && !ids["btn-printer-connection-save"].disabled);
  context.setPublishEvidence(true);
  assert.ok(ids["btn-printer-start-publish"].disabled);
  assert.ok(requests.some(r => r.url.includes("status?") && r.url.includes("profile_id=c")));
});

test("failed Apply does not release stale controls", async () => {
  const {context, ids} = await workspace("?profile_id=c", {failApply:true});
  await context.saveFleetSelection();
  assert.ok(ids["btn-printer-status-live"].disabled && ids["btn-printer-connection-save"].disabled);
  assert.equal(ids["btn-printer-fleet-save"].disabled, false);
  assert.match(ids["fleet-feedback"].textContent, /Assignment refused/);
});

test("New printer can cancel back to a preview, or register in one request without loading the previous LAN", async () => {
  const {ids, tab, requests} = await workspace("?profile_id=c");
  await ids["fleet-new"].fire();
  ids["printer-connection-access-code-input"].value = "erase";
  await ids["fleet-new"].fire();
  assert.equal(tab("c")["aria-selected"], "true");
  assert.equal(ids["printer-connection-access-code-input"].value, "");
  await ids["fleet-new"].fire();
  ids["fleet-label"].value = "Studio";
  ids["fleet-station"].value = "bench";
  ids["printer-connection-host-input"].value = "192.0.2.4";
  ids["printer-connection-serial-input"].value = "SN4";
  ids["printer-connection-access-code-input"].value = "fixture-key";
  await ids["fleet-edit"].fire();
  assert.equal(requests[1].url, "/api/printer/fleet/instances");
  assert.equal(requests[1].body.access_code, "fixture-key");
  assert.equal(requests.length, 3);
  assert.equal(tab("d")["aria-selected"], "true");
  assert.match(ids["fleet-feedback"].textContent, /Registered.*Apply/);
  assert.equal(ids["printer-connection-access-code-input"].value, "");
});

test("pending LAN edits cannot be mistaken for Save details or Verify", async () => {
  const {ids, requests, context} = await workspace();
  const before = requests.length;
  ids["printer-connection-host-input"].value = "pending";
  await ids["printer-connection-host-input"].fire("input");
  await context.changeInstance("edit");
  await context.changeInstance("verify");
  assert.equal(requests.length, before);
  assert.match(ids["fleet-feedback"].textContent, /connection/i);
  await context.saveConnection();
  assert.equal(requests[before].url, "/api/printer/connection");
  assert.equal(requests[before].headers["X-Printer-Id"], "a");
  assert.equal(requests[before].headers["X-Printer-Revision"], "3");
  assert.equal(requests[before].body.host, "pending");
  assert.equal(requests[before].body.label, undefined);
});

test("a mismatched stream is never mounted; device detail is cleared on preview", async () => {
  const {ids, context, tab} = await workspace();
  const frame = profile => ({device_screen:{camera_panel:{
    snapshot_url: "/api/printer/video-frame.jpg?profile_id=" + profile}}});
  context.renderCameraPanel(frame("a"));
  assert.match(ids["printer-camera-placeholder"].innerHTML, /profile_id=a/);
  context.renderCameraPanel(frame("b"));
  assert.doesNotMatch(ids["printer-camera-placeholder"].innerHTML, /profile_id=b/);
  ids["printer-job-summary"].textContent = "Private file";
  await tab("c").fire();
  assert.notEqual(ids["printer-job-summary"].textContent, "Private file");
});

test("Verify requires the saved station and explicit confirmation of the camera", async () => {
  const {ids, context, requests} = await workspace();
  const count = requests.length;
  ids["fleet-station"].value = "changed";
  await context.changeInstance("verify");
  assert.equal(requests.length, count);
  ids["fleet-station"].value = "cell";
  ids["fleet-camera"].value = "left-wrist";
  context.window.confirm = () => false;
  await context.changeInstance("verify");
  assert.equal(requests.length, count);
  context.window.confirm = () => true;
  await context.changeInstance("verify");
  assert.deepEqual(requests[count].body, {profile_id:"a", revision:3, camera_key:"left-wrist", route_confirmed:true});
});
