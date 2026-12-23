// Exercise the production dialog with an intercepted, offline workcell.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require("playwright");

const read = path => fs.readFileSync("web/" + path, "utf8");
const rid = "held-run";
const binding = {robot_run_id:"a".repeat(32), placement_id:"b".repeat(32)};
const base = "/api/saved-runs";

async function fixture(t, accept = false, patch = {}) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({viewport:{width:390, height:740}});
  page.setDefaultTimeout(3000);
  const html = read("templates/planning.html");
  const row = {run_id:rid, version:"c".repeat(64), label:"Empty return", mode:"live",
    kind:"return_review", held:true, can_restore:false, robot_ready:true, cycle:1,
    total_cycles:1, recovery_binding:binding, specimen_id:"part-1", ...patch};
  const programs = {run_id:rid, version:row.version, programs:{}, ready:true};
  const posts = [];
  await page.route("**/*", route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    if (req.method() === "POST") {
      posts.push([path, req.postDataJSON()]);
      if (accept) return route.fulfill({json:{ok:true, run_id:rid, status:"resuming"}});
      return route.fulfill({status:409, json:{detail:"The checkpoint changed."}});
    }
    if (path === "/live") return route.fulfill({contentType:"text/html", body:
      html.match(/<button[^>]+id="open-saved-runs"[\s\S]+?<\/button>/)[0] +
      html.match(/<dialog id="saved-runs"[\s\S]+?<\/dialog>/)[0]});
    if (path === base) return route.fulfill({json:{items:[{...row, saved:1}]}});
    if (path === base + "/" + rid) return route.fulfill({json:row});
    if (path === base + "/" + rid + "/programs") return route.fulfill({json:programs});
    return route.abort();
  });
  await page.goto("https://offline.invalid/live");
  await page.addStyleTag({content:read("static/saved_runs.css")});
  await page.addScriptTag({content:read("static/saved_runs.js")});
  await page.click("#open-saved-runs");
  await page.locator(row.kind === "interrupted" ? "#sr-next" : "#sr-devices").waitFor();
  return {page, row, programs, posts, action:page.locator("#sr-action")};
}

test("A held empty return requires new workcell checks and one explicit physical retry", async t => {
  const {page, posts, action} = await fixture(t);
  assert.match(await action.innerText(), /Review pickup/);
  await action.click();
  const flags = page.locator("#sr-return-checks input");
  assert.equal(await flags.count(), 6);
  assert.equal(await page.locator("#sr-checks").isVisible(), false);
  for (const input of await flags.all()) {
    assert.equal(await action.isDisabled(), true);
    assert.equal(await input.isChecked(), false);
    await input.check();
  }
  assert.equal(await action.isEnabled(), true);
  assert.deepEqual(posts, []);
  await action.click();
  await page.getByText(/The checkpoint changed/).waitFor();
  assert.deepEqual(posts, [[`/api/runs/${rid}/recovery/retry-empty-return`, {
    ...binding, empty_return_confirmed:true, removal_confirmed:true, specimen_placed:true, empty_pan:true,
    clear_platen:true, hands_clear:true
  }]]);
  assert.equal(await action.isVisible(), false);
  await page.click("#sr-refresh");
  await action.click();
  assert.equal(await action.isDisabled(), true);
  assert.equal(await page.locator("#sr-return-checks :checked").count(), 0);
});

test("A confirmed retry returns to Live without reposting on reload", async t => {
  const {page, posts, action} = await fixture(t, true);
  await action.click();
  for (const flag of await page.locator("#sr-return-checks input").all()) await flag.check();
  await Promise.all([page.waitForEvent("load"), action.click()]);
  assert.equal(posts.length, 1);
  assert.equal(await page.locator("#saved-runs").isVisible(), false);
});

test("Stale, missing or unready returns cannot dispatch and disposal retains its own checks", async t => {
  const {page, row, programs, posts, action} = await fixture(t);
  for (const [proof, robot, ready] of [[null,true,true], [{...binding,placement_id:""},true,true],
      [binding,false,true], [binding,true,false]]) {
    Object.assign(row, {recovery_binding:proof, robot_ready:robot});
    programs.ready = ready;
    await page.click("#sr-refresh");
    await page.locator("#sr-devices").waitFor();
    assert.doesNotMatch(await action.textContent(), /Retry pickup|Review pickup/);
    assert.equal(await page.locator("#sr-return-checks").count(), 0);
  }
  Object.assign(row, {kind:"qm_disposal", binding, robot_ready:true});
  programs.ready = true;
  await page.click("#sr-refresh");
  await page.getByText("Review disposal").click();
  assert.equal(await page.locator("#sr-checks").isVisible(), true);
  assert.equal(await action.isDisabled(), true);
  assert.deepEqual(posts, []);
});

test("Controller review is scoped to the observed incident, independent of disposal", async t => {
  const {page, row, programs, posts, action} = await fixture(t);
  Object.assign(row,{kind:"qm_disposal", robot_ready:false, binding:{}, continue_results:true});
  Object.assign(programs,{ready:false, programs:{robot:{ready:false, note:"Controller fault", incident:"d".repeat(64)}}});
  await page.click("#sr-refresh");
  await page.getByRole("button", {name:"Review controller HOLD"}).click();
  const inputs = page.locator("#sr-return-checks input");
  assert.equal(await inputs.count(),5);
  assert.ok(await action.isDisabled());
  for (const input of await inputs.all()) {
    assert.equal(await input.isChecked(),false);
    await input.check();
  }
  assert.deepEqual(posts, []);
  await action.click();
  await page.getByText(/The checkpoint changed/).waitFor();
  assert.deepEqual(posts, [[base + "/" + rid + "/hold-review", {
    version:row.version, incident:"d".repeat(64), empty:true, support:true, hands:true, attending:true, restore_hold:true
  }]]);
});

test("CAN connectivity is displayed separately from a missing controller with no action", async t => {
  const {page,row,programs,posts,action}=await fixture(t);
  Object.assign(row,{kind:"qm_disposal",robot_ready:false,binding:{},continue_results:true});
  Object.assign(programs,{ready:false,programs:{
      can:{ready:true,note:"Registered CAN links up"},
      robot:{ready:false,note:"Controller offline",next_action:"controller_offline"}}});
  await page.click("#sr-refresh");
  await page.locator("#sr-robot").waitFor();
  assert.equal(await action.isVisible(),false);
  assert.equal(await page.locator("#sr-return-checks").count(),0);
  assert.match(await page.locator("#sr-can").textContent(),/links up/);
  assert.match(await page.locator("#sr-message").textContent(),/Controller offline/);
  assert.deepEqual(posts,[]);
});

test("An interruption distinguishes completed measurement and unresolved removal", async t => {
  const {page, posts, action} = await fixture(t, false, {
    kind:"interrupted", label:"Interrupted run", held:false, can_restore:false,
    progress:{last_completed:"measure", operation:"remove", status:"unknown"}
  });
  assert.equal(await page.locator("#sr-badge").innerText(), "Interrupted");
  assert.match(await page.locator("#sr-fields").innerText(), /measure[\s\S]+remove[\s\S]+unknown/);
  assert.equal(await action.isVisible(),false);
  assert.equal(await page.locator("#sr-load").isVisible(),false);
  assert.deepEqual(posts,[]);
});

test("Server follow-up is displayed without submitting another operation", async t => {
  const {page, posts} = await fixture(t, false, {
    followup:{checks:4,checked_at:1797989250,owners:{manipulation_agent:{next_action:"verify_controller_feedback"}}}
  });
  assert.match(await page.locator("#sr-fields").innerText(), /Server checks[\s\S]+4[\s\S]+verify_controller_feedback/);
  assert.deepEqual(posts,[]);
});

test("Torn records do not display the previous operation as the latest", async t => {
  const {page, posts} = await fixture(t, false, {kind:"interrupted", held:false, can_restore:false,
    progress:{last_completed:"measure", operation:"measure", status:"unknown",partial_tail:true}});
  assert.match(await page.locator("#sr-next").innerText(), /cut short/);
  assert.match(await page.locator("#sr-fields").innerText(), /Last readable operation/);
  assert.deepEqual(posts,[]);
});

for (const side of ["left","right"]) test(`Controller review binds ${side} without a side selector`, async t => {
  const {page, row, programs, posts, action} = await fixture(t);
  Object.assign(row,{kind:"qm_disposal", robot_ready:false, binding:{}});
  Object.assign(programs,{ready:false, programs:{robot:{ready:false, note:"Controller fault",
    incident:"d".repeat(64), reset_side:side}}});
  await page.click("#sr-refresh");
  await page.getByRole("button", {name:"Review controller HOLD"}).click();
  const panel = page.locator("#sr-return-checks");
  assert.match(await panel.innerText(), new RegExp("on the "+side+" arm only"));
  assert.doesNotMatch(await panel.innerText(), /both torques/);
  assert.match(await page.locator("#sr-note").innerText(), new RegExp((side==="left"?"right":"left")+" arm stays in HOLD"));
  assert.equal(await panel.locator("input").count(),5);
  assert.ok(await action.isDisabled());
  assert.deepEqual(posts, []);
});
