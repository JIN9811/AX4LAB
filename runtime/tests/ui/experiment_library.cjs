// Exercise the dashboard and IDE against the real non-actuating API in an isolated process.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {spawn} = require("node:child_process");
const {chromium} = require("playwright-core");
const python = process.env.AX4LAB_TEST_PY;
if (!python) throw Error("Set AX4LAB_TEST_PY to the disconnected runtime Python command.");
const [exe, ...args] = python.split(" ");
const server = spawn(exe, [...args, "-Wignore", "-u", "-c", `
import json,sys
from fastapi.testclient import TestClient
from app import main
client=TestClient(main.app,base_url="http://127.0.0.1",client=("127.0.0.1",5555))
for line in sys.stdin:
    method,url,body=json.loads(line)
    result=client.request(method,url,content=body,headers={"Content-Type":"application/json"})
    print(json.dumps([result.status_code,result.text]),flush=True)
`], {stdio:["pipe","pipe","inherit"]});
const queue=[];
require("node:readline").createInterface({input:server.stdout}).on("line", line=>{
  if (line.startsWith("[")) queue.shift()(JSON.parse(line));
});
function api(method,url,body) {
  return new Promise(resolve=>{ queue.push(resolve); server.stdin.write(JSON.stringify([method,url,body])+"\n"); });
}
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
 try {
  const page=await browser.newPage({viewport:{width:1920,height:1080}});
  const errors=[], launches=[];
  await page.addInitScript(()=>{window.EventSource=class { addEventListener(){} close(){} };});
  page.on("pageerror",e=>errors.push(String(e)));
  page.on("console",msg=>{ if (["warning","error"].includes(msg.type())) console.log(msg.type(),msg.text().slice(0,180)); });
  page.setDefaultTimeout(8000);
  await page.route("**/*",async route=>{
    const req=route.request(), url=new URL(req.url()), p=url.pathname;
    if(url.origin!=="http://127.0.0.1") return route.abort();
    if(p.startsWith("/static/") && !p.includes("..") && fs.existsSync("web"+p)) return route.fulfill({path:"web"+p});
    if (req.method()==="GET" && /^\/module-assets\/[a-z_]+\/live_report\.js$/.test(p)) {
      const [status,body]=await api("GET",p,null);
      assert.equal(status,200,p);
      return route.fulfill({status,body,contentType:"text/javascript"});
    }
    if (p==="/api/events/stream") return route.fulfill({contentType:"text/event-stream",body:": idle\n\n"});
    if (p==="/api/run/start") {
      launches.push(req.postDataJSON());
      return route.fulfill({json:{ok:true}});
    }
    if ((req.method()==="GET" && (/^\/(|ide|live)$/.test(p) || /^\/api\/(graphs|experiments|experiment\/devices|state|handlers|modules|packages|runtime\/agent-manifests|planning\/session)\b/.test(p))) ||
      (req.method()==="POST" && (/^\/api\/experiments(\/select)?$/.test(p) || /^\/api\/graphs\/\w+\/dry-run$/.test(p)))) {
      const [status,body]=await api(req.method(),p+url.search,req.postData());
      if (status>=400) console.log(p,status,body.slice(0,200));
      return route.fulfill({status,body,contentType:p.startsWith("/api")?"application/json":"text/html"});
    }
    return route.fulfill({json:{ok:true,events:[],profiles:[],agents:[],modules:[]}});
  });
  const shot=async name=>process.env.AX4LAB_SCREEN_DIR && page.screenshot({path:process.env.AX4LAB_SCREEN_DIR+"/"+name+".png"});
  page.on("dialog",d=>d.accept("Compression trial"));
  await page.goto("http://127.0.0.1/");
  await page.waitForSelector("#experiment-select:not(:disabled)");
  assert.equal(await page.inputValue("#experiment-select"),"atr_closed_loop");
  assert.ok(await page.title());
  assert.equal(new URL(page.url()).pathname,"/");
  assert.equal(await page.locator("vite-error-overlay, nextjs-portal").count(),0);
  const cell=page.locator("#workcell-route");
  const stages=cell.getByRole("button");
  assert.equal(await stages.count(),4,"The closed loop must show its route before opening setup details");
  assert.match(await stages.first().innerText(), /pickup/i);
  assert.match(await stages.first().innerText(), /unverified|not verified|no verified|not assigned/i);
  await stages.first().click();
  assert.equal(await stages.first().getAttribute("aria-expanded"),"true");
  await stages.nth(1).press("Enter");
  assert.equal(await stages.first().getAttribute("aria-expanded"),"false");
  assert.equal(await stages.nth(1).getAttribute("aria-expanded"),"true");
  await stages.nth(1).press("Enter");
  assert.equal(await stages.nth(1).getAttribute("aria-expanded"),"false");
  assert.equal(launches.length,0);
  await page.click("#experiment-picker summary");
  assert.match(await page.innerText("#experiment-evidence"), /Specimen route:/);
  await page.click("#experiment-picker summary");
  await page.goto("http://127.0.0.1/ide?graph=atr_closed_loop");
  await page.waitForFunction(()=>document.querySelector("#ide-graph-select")?.value==="atr_closed_loop");
  await page.locator(".wb-menus summary").first().click();
  await page.click("#ide-save-experiment");
  await page.waitForFunction(()=>document.querySelector("#ide-graph-select")?.value.startsWith("exp_"));
  const id=await page.inputValue("#ide-graph-select");
  await shot("ide");
  await page.goto("http://127.0.0.1/");
  await page.selectOption("#experiment-select",id);
  await page.waitForFunction(()=>document.querySelector("#btn-open-runtime-ide").href.includes("exp_"));
  await page.click("#experiment-dry-run");
  await page.waitForFunction(()=>document.querySelector("#experiment-status").textContent.includes("Dry-run passed"));
  await page.fill("#experiment-goal","Measure compression stiffness");
  await page.waitForSelector("#live-boot-cover",{state:"hidden"});
  await page.click("#experiment-picker summary");
  await page.locator("#experiment-picker").evaluate(el=>el.parentElement.scrollIntoView({block:"center",behavior:"instant"}));
  await shot("main");
  await page.click("#experiment-picker summary");
  await page.click("#btn-start");
  await page.waitForFunction(()=>document.querySelector("#run-action-status").textContent.includes("Accepted"));
  assert.equal(launches.length,1);
  assert.equal(launches[0].experiment.id,id);
  const plan=new URL(await page.locator("#experiment-plan").getAttribute("href"),page.url());
  assert.equal(plan.searchParams.get("experiment"),id);
  assert.equal(plan.searchParams.get("revision"),launches[0].experiment.revision);
  assert.equal(launches[0].goal,"Measure compression stiffness");
  await page.reload();
  await page.waitForFunction(id=>document.querySelector("#experiment-select")?.value===id,id);
  await page.setViewportSize({width:390,height:844});
  await page.waitForSelector("#live-boot-cover",{state:"hidden"});
  await page.waitForSelector("#experiment-select:not(:disabled)");
  await page.locator("#experiment-select").scrollIntoViewIfNeeded();
  await shot("mobile");
  assert.ok(await page.locator("#experiment-select").evaluate(el=>el.getBoundingClientRect().right<=innerWidth));
  assert.ok(await cell.evaluate(el=>el.scrollWidth<=el.clientWidth && el.getBoundingClientRect().right<=innerWidth));
  await page.selectOption("#mode-select","replay");
  assert.ok(await page.locator("#experiment-select").isHidden());
  assert.ok(await cell.isHidden());
  await page.setViewportSize({width:1920,height:1080});
  plan.searchParams.set("auto","0");
  await page.goto(plan.toString());
  await page.waitForSelector("#live-boot-cover",{state:"hidden"});
  await page.waitForFunction(()=>document.getElementById("live-experiment-setup-panel")?.textContent.includes("Compression trial"));
  await page.locator('.binder-tab[data-agent-id="orchestrator"]').click();
  await page.waitForSelector('[data-block-id="__experimental_package__"]');
  await page.locator('[data-block-id="__experimental_package__"] button').first().click();
  assert.match(await page.innerText("#live-experiment-setup-panel"), /Compression trial/);
  await shot("live");
  const reviewed=[];
  await page.route("**/api/experiments/workcell*",async route=>{
    if(route.request().method()==="POST"){
      reviewed.push(route.request().postDataJSON());
      return route.fulfill({json:{reviewed:true}});
    }
    return route.fulfill({json:{utm:"QM100T · UTM_QM",size:[50,50,50],revision:"b".repeat(64),
      task:{task_id:"printer-scale-utm-left",revision:12},issues:[]}});
  });
  await page.evaluate(()=>{
    renderResearchReview({mode:"live",setup:{revision:3},pending_request:{pending_id:"workcell-test",
      purpose:"run_review",request:{agreed_inputs:{goal:"Compression trial"},review:{identity:{setup_revision:3,
        graph_digest:"a".repeat(64)},graph:{id:"test",version:1,entry:"design",transitions:[]}}}}});
    document.getElementById("live-research-review").showModal();
  });
  assert.equal(await page.locator("#workcell-review-open").count(),1);
  await page.click("#workcell-review-open");
  const form=page.locator("#workcell-parameters");
  await form.locator("[name=speed_mm_min]").fill("2");
  await form.locator("[name=end_displacement_mm]").fill("25");
  await form.locator("[name=load_range_kgf]").selectOption("2000");
  await form.locator("button[type=submit]").click();
  assert.equal(reviewed.length,0);
  await form.locator("[name=fit]").check();
  await form.locator("[name=speed_mm_min]").focus();
  await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await shot("workcell-review");
  await form.locator("button[type=submit]").click();
  await page.getByText(/Workcell confirmed/).waitFor();
  assert.equal(reviewed.length,1);
  assert.deepEqual(reviewed[0].parameters,{speed_mm_min:2,end_displacement_mm:25,load_range_kgf:2000});
  assert.equal(launches.length,1);
  assert.deepEqual(errors,[]);
  console.log("Passed: IDE save, selection, dry-run, goal, launch payload, reload, mobile, replay.");
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>server.kill());
