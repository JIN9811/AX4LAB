// Offline browser test: exercise the real catalog and profile store in a temporary memory root.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os");
const {execFileSync}=require("node:child_process");
const {chromium}=require("playwright-core");
const python=process.env.AX4LAB_PYTHON || "python3";
const memory=fs.mkdtempSync(path.join(os.tmpdir(),"canvas-test-"));
const script=`
import json,sys
from pathlib import Path
from app.live_canvas import catalog_for, edit, read_profiles, Conflict
root=Path(sys.argv[1])
catalog=catalog_for(Path("graphs").resolve())
try:
    if sys.argv[2]=="GET": result=read_profiles(root,catalog)
    else: result=edit(root,catalog,json.load(sys.stdin),save=sys.argv[2]=="PUT")
except Conflict as error:
    result={"conflict":True,"detail":str(error)}
print(json.dumps(result))`;

test("Live Canvas edits the next view without contacting a device", async t=>{
  const html=fs.readFileSync('web/templates/live_canvas.html','utf8');
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:1920,height:1080}});
  page.setDefaultTimeout(4000);
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',event=>{if(['warning','error'].includes(event.type()))errors.push(event.text())});
  await page.route("**/*",route=>{
    const req=route.request(), url=new URL(req.url());
    const p=url.pathname;
    if (url.origin==="http://127.0.0.1") {
      if(p==="/ide/live-canvas")return route.fulfill({contentType:"text/html",body:html});
      if(p.startsWith("/static/"))return route.fulfill({path:path.resolve("web","."+p)});
      if(p==='/api/planning/route-design/live-canvas/'+'a'.repeat(64) && req.method()==='GET'){
        const data=JSON.parse(execFileSync(python,['-B','-c',script,memory,'GET'],{encoding:'utf8'}));
        const stages=['equipment','analysis','guardian'].map(owner=>({owner,stage:owner}));
        data.catalog=Object.fromEntries(stages.map(({owner})=>[owner,data.catalog[owner]]));
        return route.fulfill({json:{...data,review:{revision:3,installed_match:false,holds:1,stages,
          hold_codes:['installed_graph'],metrics:[{metric:'peak_force_n',unit:'N'},{metric:'mass_g',unit:'g'}],
          operations:[{stage:'analysis',operation:'measure_force'}],
          recorded:{peak_force_n:31.2},cycle:2,bindings:[],setup:[]}}});
      }
      if(["/api/live-canvas","/api/live-canvas/validate"].includes(p)){
        const payload=execFileSync(python,['-B','-c',script,memory,req.method()],{input:req.postData()||'',encoding:'utf8'});
        const json=JSON.parse(payload);
        return route.fulfill({json,status:json.conflict?409:200});
      }
    }
    errors.push(p);return route.abort();
  });
  await page.goto("http://127.0.0.1/ide/live-canvas");
  assert.match(await page.title(),/Live Canvas/);
  const el=s=>page.locator(s);
  const shot=name=>process.env.CANVAS_QA ? page.screenshot({path:path.join(process.env.CANVAS_QA,name+'.png')}) : null;
  const card=id=>el('#canvas-grid [data-canvas-id="'+id+'"]');
  const first=()=>el('#canvas-grid [data-canvas-id]').first().getAttribute('data-canvas-id');
  await el('#agent').selectOption('design');
  await card("contract").waitFor();
  assert.equal(await first(),"contract");
  await shot('canvas');
  await card("specimens").dragTo(card("contract"));
  assert.equal(await first(),"specimens");
  await el("#undo").click();
  const handle=await card('contract').locator('.resize').boundingBox();
  await page.mouse.move(handle.x+handle.width/2,handle.y+handle.height/2);
  await page.mouse.down();
  await page.mouse.move(handle.x+handle.width/2+105,handle.y+handle.height/2,{steps:8});
  await page.mouse.up();
  assert.equal(await el("#width").inputValue(),"4");
  await el("#undo").click();
  await card('specimens').click();
  await el('#earlier').press("Enter");
  assert.equal(await first(),"specimens");
  await el('#undo').click();
  assert.equal(await first(),"contract");
  await el('#redo').click();
  await el('#width').selectOption('7');
  await el('#label').fill('Built specimens');
  await el('#label').press('Tab');
  assert.equal(await card('specimens').locator('h4').innerText(),'Built specimens');
  await el('#hide').click();
  assert.equal(await card('specimens').count(),0);
  await el('#undo').click();
  await el('#preview').click();
  assert.equal(await el('#inspector').isVisible(),false);
  for (const id of ['save','new','history','profile','undo','redo']) {
    assert.ok(await el('#'+id).isDisabled(),id+' must be disabled in preview');
  }
  await el('#validate').click();
  await page.getByText("Layout valid",{exact:true}).waitFor();
  assert.ok(await el('#save').isDisabled());
  await shot('preview');
  await el('#preview').click();
  assert.equal(await el('#save').isDisabled(),false);
  await el('#validate').click();
  await page.getByText("Layout valid",{exact:true}).waitFor();
  await el('#save').click();
  await page.getByText("Saved for next run",{exact:true}).waitFor();
  await page.reload();
  await el('#agent').selectOption('design');
  await card('specimens').waitFor();
  assert.equal(await first(),"specimens");
  assert.equal(await card('specimens').evaluate(c=>getComputedStyle(c).gridColumnStart),'span 7');
  await el('#history').click();
  await el('dialog[open]').waitFor();
  await el('#version-list button').first().click();
  assert.equal(await first(),"contract");
  assert.equal(await el('#save').isDisabled(),false);
  page.once('dialog',dialog=>dialog.accept());
  await page.reload();
  await el('#agent').selectOption('design');
  assert.equal(await first(),"specimens");
  await el('#agent').selectOption('guardian');
  assert.equal(await el('#hide').isDisabled(),true);
  await el('#agent').selectOption('design');
  await page.setViewportSize({width:390,height:844});
  await shot('mobile');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await card('specimens').click();
  await el('#width').waitFor();
  await el('#width').selectOption('6');
  const concurrent={name:'Another window',revision:1,pages:{}};
  execFileSync(python,['-B','-c',script,memory,'PUT'],{input:JSON.stringify(concurrent)});
  await el('#save').click();
  await el('#reload').waitFor();
  await el('#width').selectOption('5');
  assert.equal(await el('#reload').isVisible(),true);
  assert.ok(await el('#save').isDisabled());
  page.once('dialog',dialog=>dialog.accept());
  await el('#reload').click();
  await page.getByText("Rev 2 · Active",{exact:true}).waitFor();
  assert.equal(await el('#reload').isVisible(),false);
  await page.goto('about:blank');
  await page.goto('http://127.0.0.1/ide/live-canvas#review='+'a'.repeat(64));
  await el('#agent option').first().waitFor({state:'attached'});
  assert.equal(await el('#agent').inputValue(),'equipment');
  assert.equal(await el('#save').isVisible(),false);
  assert.equal(await el('#preview').isVisible(),false);
  assert.equal(await el('#agent option').count(),3);
  assert.match(await el('#message').innerText(),/Review only/);
  await el('#agent').selectOption('analysis');
  await card('measured_response').waitFor();
  assert.match(await el('#review-info').innerText(),/Installed graph differs/);
  assert.match(await el('#review-info').innerText(),/Recorded.*31.2 N/);
  assert.match(await el('#review-info').innerText(),/mass_g: Unavailable/);
  assert.match(await el('#review-info').innerText(),/measure_force/);
  assert.equal(await el('#review-info a').getAttribute('href'),'/live#live-route-planning');
  assert.ok(await el('#route-stages').evaluate(n=>n.scrollWidth<=n.clientWidth));
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await shot('review-phone');
  await page.setViewportSize({width:1920,height:1080});
  await shot('review');
  await el('[data-review-index="2"]').click();
  await card('gates').waitFor();
  assert.deepEqual(errors.filter(message=>!message.includes('409 (Conflict)')),[]);
});
