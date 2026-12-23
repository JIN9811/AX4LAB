// Exercise the real dialog and command handlers without an instrument or remote server.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const read = file => fs.readFileSync("web/" + file, "utf8");
const root = "/api/planning/setups";
const session = "review-1";
const initial = {
  goal: "압축 에너지 최대화", material: "PLA", geometry_type: "gyroid",
  specimen_size_mm: [50,50,50], specimen_count: 8, initial_design_size: 4,
  requested_trial: {speed_mm_min: 50, load_range_kgf: 2000, end_displacement_mm: 35},
  requested_printer: {profiles: [{label: "3DP-20P-425"}, {label: "3DP-20P-450"}]},
};
const saved = {id:"test-record", name:"<img src=x onerror=alert(1)>", inputs:initial, digest:"e".repeat(64),
               saved_at:"2026-12-20T01:02:03Z", experiment:{id:"atr_closed_loop"}};
async function openPage(browser, width) {
  const html = read("templates/planning.html");
  const dialog = html.match(/<dialog id="research-setups"[\s\S]+?<\/dialog>/);
  const open = html.match(/<button[^>]+id="open-research-setups"[\s\S]+?<\/button>/);
  assert.ok(open && dialog, "Expose Setups in the Live toolbar");
  const calls = [], errors = [];
  const page = await browser.newPage({viewport:{width, height:720}});
  page.setDefaultTimeout(6000);
  page.on("pageerror", e => errors.push(e.message));
  const state = {ok:true, scope:"a".repeat(64), current:initial, planning_session_id:session, setups:[saved]};
  await page.route("**/*", async route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    if (path === "/live") {
      return route.fulfill({contentType:"text/html", body:'<body class="planning-live-body"><div id="live-chat-page">' +
        open[0] + '</div>' + dialog[0] + '</body>'});
    }
    calls.push([path,req.postDataJSON()]);
    if (path === root && req.method() === "GET") return route.fulfill({json:state});
    if (path === root && req.method() === "POST") {
      const row = {...saved,name:req.postDataJSON().name,id:"other"};
      state.setups.unshift(row);
      return route.fulfill({json:{ok:true,setup:row}});
    }
    if (path === root+"/test-record/load") return route.fulfill({json:{ok:true,planning_session_id:"fresh"}});
    return route.fulfill({status:409,json:{detail:"Review the selected setup again."}});
  });
  await page.goto("http://localhost/live");
  await page.addStyleTag({content:read("static/styles.css") + read("static/research_setups.css")});
  await page.evaluate(s => {
    window.persistPlanningSessionId = id => sessionStorage.setItem("bound",id);
    window.ensurePlanningSessionId = () => s;
  },session);
  await page.addScriptTag({content:read("static/research_setups.js")});
  return {page,calls,state,errors};
}

test("Live shows exact plan and printer values, including at phone width", async () => {
  const browser = await chromium.launch();
  try {
    for (const width of [360,768,1366]) {
      const {page,calls,errors} = await openPage(browser,width);
      await page.click("#open-research-setups");
      await page.locator("#rs-library button[data-load]").waitFor();
      const list = await page.innerText("#rs-library");
      for (const text of ["3DP-20P-425","3DP-20P-450","2,000 kgf","50 mm/min","35 mm","Gyroid",
                          "50 × 50 × 50 mm", saved.name]) assert.ok(list.includes(text),text);
      assert.equal(await page.locator("#research-setups img").count(),0);
      assert.equal(await page.locator("#research-setups").evaluate(el =>
        el.clientWidth >= el.scrollWidth-1 && el.getBoundingClientRect().width <= innerWidth),true);
      await page.fill("#rs-name","Second plan");
      await page.click("#rs-save");
      await page.getByText("Second plan",{exact:true}).first().waitFor();
      assert.deepEqual(calls.filter(x=>x[1]),[[root,{name:"Second plan",scope:"a".repeat(64)}]]);
      await page.keyboard.press("Escape");
      await page.locator("#research-setups").waitFor({state:"hidden"});
      assert.deepEqual(errors,[]);
      await page.close();
    }
  } finally {await browser.close();}
});

test("Setup commands resolve exact names and retain stale or rejected drafts", async () => {
  const browser = await chromium.launch();
  try {
    const {page,calls,state,errors} = await openPage(browser,520);
    const run = message => page.evaluate(m => window.ResearchSetups.command(m),message);
    assert.equal(await run("셋업 계획을 바꿔 줘"),false);
    assert.equal(await run("/setup-notes"),false);
    assert.equal(calls.length,0);
    assert.equal(await run("/셋업 저장 나의 실험 2"),true);
    await page.getByText("나의 실험 2",{exact:true}).first().waitFor();
    await page.click("#rs-close");
    assert.equal(await run("/setup load 나의 실험"),true);
    await page.getByText(/exact name/i).first().waitFor();
    assert.equal(calls.filter(x=>x[1]).length,1);
    await page.click("#rs-close");
    await run("/setup load 나의 실험 2");
    await page.getByText("Review the selected setup again.").waitFor();
    state.planning_session_id = "another";
    await page.click("#rs-close");
    await run("/setup save A changed session");
    await page.getByText(/session changed/i).first().waitFor();
    assert.equal(calls.filter(x=>x[1]).length,2);
    assert.deepEqual(errors,[]);
  } finally { await browser.close(); }
});

test("Loading sends one stored identity, opens the new planning session and never starts a run", async () => {
  const browser = await chromium.launch();
  try {
    const {page,calls,errors} = await openPage(browser,460);
    await page.click("#open-research-setups");
    const reload = page.waitForResponse(response => response.request().isNavigationRequest());
    await page.click("#rs-library button[data-load]");
    await reload;
    await page.waitForURL("**/live#research-setup", {waitUntil:"load"});
    await page.locator("#open-research-setups").waitFor();
    assert.equal(await page.evaluate(()=>sessionStorage.getItem("bound")),"fresh");
    assert.deepEqual(calls.filter(x=>x[1]),[[root+"/test-record/load",{scope:"a".repeat(64),digest:saved.digest}]]);
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
});

test("Changed devices require a reviewed revision, never an implicit redirect from Chat", async () => {
  const browser = await chromium.launch();
  try {
    const {page,calls,state} = await openPage(browser,360);
    state.experiment = {id:"atr_closed_loop",revision:"c".repeat(64)};
    await page.evaluate(name=>window.ResearchSetups.command("/setup load "+name),saved.name);
    await page.getByText(/changed settings below/).waitFor();
    assert.equal(calls.filter(x=>x[1]).length,0);
    const load = page.getByRole("button",{name:"Use current settings"});
    const next = page.waitForResponse(response=>response.request().isNavigationRequest());
    await load.click();
    await next;
    assert.deepEqual(calls.filter(x=>x[1]),[[root+"/test-record/load",{
      scope:state.scope,digest:saved.digest,current_revision:state.experiment.revision
    }]]);
  } finally {await browser.close();}
});


test("A custom graph and independent Experimental Setup edits are visible and saveable without Chat", async () => {
  const browser = await chromium.launch();
  try {
    const {page,calls,state,errors} = await openPage(browser,360);
    const graph = {name:"Gyroid process",id:"exp_design",version:3,nodes:8,edges:9,digest:"b".repeat(64),
      stages:["design","specimen","equipment","analysis"]};
    state.current = {};
    state.experiment = {id:graph.id,revision:"a".repeat(64)};
    state.details = {graph,pinned:true,owner_inputs:[]};
    state.setups = [{...saved,graph,experiment:state.experiment}];
    await page.click("#open-research-setups");
    await page.locator("#rs-current .rs-graph").waitFor();
    assert.match(await page.innerText("#rs-current"),/Gyroid process · v3/);
    assert.match(await page.innerText("#rs-current"),/8 nodes · 9 edges/);
    assert.ok(await page.isEnabled("#rs-name"));
    state.details = {graph,pinned:false,owner_inputs:[{topic:"bo.acquisition",value:"expected_improvement"},
      {topic:"research.goal",value:"<b>재료</b>"}],review_required:["settings.utm"]};
    await page.click("#rs-refresh");
    await page.locator("#rs-current .rs-drafts").waitFor();
    assert.match(await page.innerText("#rs-current"),/expected_improvement/);
    assert.match(await page.innerText("#rs-current"),/BO acquisition/);
    assert.match(await page.innerText("#rs-current"),/settings.utm/);
    assert.equal(await page.locator("#rs-current b").count(),0);
    await page.click("#rs-current summary");
    await page.getByText(graph.digest,{exact:true}).first().waitFor();
    assert.ok(await page.locator("#research-setups").evaluate(el => el.clientWidth >= el.scrollWidth-1));
    await page.fill("#rs-name","오른쪽 연구");
    await page.click("#rs-save");
    await page.getByText("오른쪽 연구",{exact:true}).first().waitFor();
    assert.deepEqual(calls.filter(c=>c[1]),[[root,{name:"오른쪽 연구",scope:state.scope}]]);
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
});
