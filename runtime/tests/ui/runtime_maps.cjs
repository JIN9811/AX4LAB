// Offline graph regression checks. No request reaches a controller or a device.
const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const engine = require('playwright-core')[process.env.AX4LAB_BROWSER || 'chromium'];
const python = process.env.AX4LAB_PYTHON || 'python3';
const {graph} = JSON.parse(execFileSync(python, ['-c',
  'import json, sys, yaml; print(json.dumps(yaml.safe_load(sys.stdin)))'],
  {input:fs.readFileSync('graphs/configs/atr_closed_loop.yaml')}));
const links = graph.edges.filter(edge => edge.metadata?.runtime_edge);
let browser;
before(async () => { browser = await engine.launch(); });
after(async () => browser?.close());

async function open(t, route = '/ide', sessionDown = false, recover = null) {
  const page = await browser.newPage({viewport:{width:1920,height:1080}, reducedMotion:'reduce'});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  page.setDefaultTimeout(3500);
  const html = execFileSync(python, ['-c', 'import jinja2,sys; print(jinja2.Environment(loader=jinja2.FileSystemLoader("web/templates")).get_template(sys.argv[1]).render(title="Graph test", replay=False))',
    route === '/ide' ? 'runtime_ide.html' : 'planning.html'], {encoding:'utf8'});
  await page.addInitScript(() => { window.EventSource = class {addEventListener() {} close() {}}; });
  if (recover) await page.addInitScript(() => localStorage.setItem('autonomousLivePlanningSessionId','closed'));
  await page.route('**/*', r => {
    const url = new URL(r.request().url()), p = url.pathname;
    if (p === '/api/ui/live-fullscreen') return r.fulfill({json:{ok:false}});
    if (p.endsWith('/approvals')) return r.fulfill({json:{pending:[]}});
    // History lookup is a read-only POST. Still flag all mutations on session recovery.
    if (p === '/api/planning/chat/threads' && r.request().method() === 'POST' &&
        r.request().postDataJSON().action === 'list') return r.fulfill({json:{threads:[]}});
    if (recover && r.request().method() !== 'GET') recover.writes.push(p);
    if (recover?.idle && p === '/api/planning/bootstrap' && r.request().method() === 'POST') {
      recover.sent = r.request().postDataJSON();
      recover.greeting = {role:'orchestrator', bootstrap:true, ok:true, model:'endpoint:api-main', content:'Hello from the active endpoint.'};
      return r.fulfill({json:{ok:true,session:{planning_session_id:'current',
        state:{stage:'idle',run_id:recover.run,active_session_id:'current'},message_total:1,messages:[recover.greeting]}}});
    }
    if (url.origin !== 'http://127.0.0.1' || r.request().method() !== 'GET') return r.abort();
    if (p === route) return r.fulfill({contentType:'text/html', body:html});
    if (p.startsWith('/static/')) {
      const file = path.resolve('web', '.' + p);
      if (file.startsWith(path.resolve('web/static') + path.sep) && fs.existsSync(file)) return r.fulfill({path:file});
    }
    if (p === '/api/graphs') return r.fulfill({json:{graphs:[{id:graph.id}]}});
    if (p === '/api/graphs/' + graph.id) return r.fulfill({json:{graph}});
    if (p === '/api/runtime/agent-manifests') return r.fulfill({json:{agents:[{id:'orchestrator'},{id:'design'}]}});
    if (p === '/api/planning/session' && sessionDown) return r.fulfill({status:503,json:{detail:'Unavailable'}});
    if (recover && p === '/api/state') return r.fulfill({json:{state:{active_session_id:'current',run_id:'new-run'}}});
    if (recover && p === '/api/planning/session') {
      if (url.searchParams.get('session_id') === 'closed') return r.fulfill({status:409,json:{detail:recover.detail}});
      if (recover.idle) return r.fulfill({json:{planning_session_id:'current',
        state:{stage:'idle',run_id:recover.run,active_session_id:'current'},
        runtime:{backend:{name:'vllm'},backend_fallback:'openai'},
        message_total:recover.greeting ? 1 : 0,messages:recover.greeting ? [recover.greeting] : []}});
      return r.fulfill({json:{planning_session_id:'current',state:{stage:'design',run_id:recover.run},messages:[]}});
    }
    if (p === '/api/guardian/status') return r.fulfill({json:{run_id:'previous-run'}});
    return r.fulfill({json:{state:{stage:'idle'},is_running:false,events:[],messages:[]}});
  });
  await page.goto('http://127.0.0.1' + route + (recover ? '?auto=1&backend=openai' : ''), {waitUntil:'domcontentloaded'});
  if (recover) await page.keyboard.press('Escape');
  if (route === '/ide') await page.locator('.runtime-ide-node').first().waitFor();
  else await page.locator('[data-agent-id=orchestrator].binder-tab').click();
  return page;
}

const closed = 'This research review is closed. Its outcome cannot be resumed from chat.';
test('Chat, ORC and System share the reviewed route; remote System requires explicit public Q&A', async t => {
  const page = await open(t, '/live');
  const local = {available:true,provider:'vllm',model:'Local',route_revision:'local',local_recall:true};
  const cloud = {available:true,provider:'openai',model:'API test',route_revision:'cloud',local_recall:false,remote_recall:true};
  const settings = [];
  await page.route('**/api/planning/chat/memory',r=>{
    const body=r.request().postDataJSON();
    settings.push(body);
    return r.fulfill({json:{enabled:body.action==='enable',revision:body.action==='enable'?'c'.repeat(32):'',items:[]}});
  });
  await page.evaluate(session => LiveConversation.sync(session), {
    planning_session_id:'current',state:{run_id:'run'},attachment_options:local,chat_options:cloud,
  });
  await page.locator('#live-tab-chat').click();
  const destination = page.locator('#conversation-destination');
  await page.locator('#conversation-memory').click();
  const toggle=page.locator('#chat-memory-switch');
  page.once('dialog',dlg=>dlg.dismiss());
  await toggle.click();
  assert.equal(await toggle.isChecked(),false);
  assert.equal(settings.some(s=>s.action==='enable'),false);
  page.once('dialog',dlg=>dlg.accept());
  await toggle.check();
  await page.locator('#conversation-memory[data-enabled=true]').waitFor();
  assert.equal(settings.at(-1).confirmed,true);
  await page.locator('#chat-memory-close').click();
  const calls = [];
  await page.route('**/api/planning/chat', r => {
    calls.push(r.request().postDataJSON());
    return r.fulfill({json:{answer:'Received'}});
  });
  for (const mode of ['chat','orc','system']) {
    await page.locator('[data-conversation-mode='+mode+']').click();
    assert.equal(await destination.textContent(),'API  /  API test');
    if (mode==='orc') {
      assert.equal(await page.evaluate(()=>collectPlanningPayload('Hi').route_revision),'cloud');
      continue;
    }
    await page.locator('#conversation-text').fill('Hi');
    if(mode==='system') {
      page.once('dialog', dlg=>dlg.dismiss());
      await page.locator('#conversation-send').click();
      assert.equal(calls.length,1);
      page.once('dialog', dlg=>dlg.accept());
    }
    await page.locator('#conversation-send').click();
    await page.getByText('Received',{exact:true}).filter({visible:true}).first().waitFor();
  }
  assert.deepEqual(calls.map(c=>c.route_revision),['cloud','cloud']);
  assert.equal(calls[0].memory_revision,'c'.repeat(32));
  assert.equal(calls[1].memory_revision,undefined);
  assert.equal(calls[1].public_question,true);
  assert.equal(calls[1].history,undefined);
});
test('Idle Firefox-style session recovery greets via the current endpoint once, including on reload', async t => {
  const recover = {detail:closed,run:'new-run',writes:[],idle:true};
  const page = await open(t,'/live',false,recover);
  const ready = page.locator('.live-runtime-title.orchestrator-ready');
  await ready.waitFor({state:'attached',timeout:1700});
  assert.equal(recover.sent.session_id,'current');
  assert.equal(recover.sent.backend,'openai');
  await page.reload({waitUntil:'domcontentloaded'});
  await ready.waitFor({state:'attached',timeout:1700});
  assert.deepEqual(recover.writes,['/api/planning/bootstrap']);
  recover.greeting = null;
  await page.reload({waitUntil:'domcontentloaded'});
  await ready.waitFor({state:'attached',timeout:1700});
  assert.deepEqual(recover.writes,['/api/planning/bootstrap','/api/planning/bootstrap']);
});

for (const [detail, run, expected] of [[closed,'new-run','current'],[closed,'changed','closed'],
  ['An interrupted research turn requires reconciliation or an explicit new session.','new-run','closed']]) {
  test('session sync with ' + detail.slice(0,20) + ' and ' + run + ' keeps ' + expected, async t => {
    const recover = {detail,run,writes:[]};
    const page = await open(t,'/live',false,recover);
    await page.waitForFunction(() => /State: (ok|error)/.test(document.querySelector('#live-sync-chip').title));
    assert.equal(await page.evaluate(() => localStorage.getItem('autonomousLivePlanningSessionId')), expected);
    const status = await page.locator('#live-sync-chip').getAttribute('title');
    assert.match(status,expected === 'current' ? /State: ok/ : /State: error/);
    assert.deepEqual(recover.writes, []);
  });
}

for (const outage of [true, false]) {
  test('ORC map loads independently of ' + (outage ? 'failed session sync' : 'stale Guardian data'), async t => {
    const page = await open(t, '/live', outage);
    const counts = page.locator('.ar-orc-map-meta strong');
    await counts.first().waitFor();
    await page.waitForFunction(n => document.querySelectorAll('.ar-orc-map-meta strong')[1]?.textContent === String(n),
      graph.nodes.length, {timeout:1700}).catch(() => {});
    assert.equal(await counts.nth(1).textContent(), String(graph.nodes.length));
    assert.equal(await counts.nth(2).textContent(), String(links.length));
    if (outage) {
      assert.match(await page.locator('#live-sync-chip').getAttribute('title'), /503/);
      assert.match(await counts.nth(3).textContent(), /config|unavailable|—/i);
    }
  });
}

test('IDE opens the full map and still allows filtering', async t => {
  const page = await open(t);
  const edges = page.locator('path.runtime-ide-edge');
  assert.equal(await edges.count(), links.length);
  await page.selectOption('#ide-edge-layer','execution');
  assert.ok(await edges.count() < links.length);
});

test('Fit contains every node after manual zoom and resizing the editor', async t => {
  const page = await open(t);
  await page.click('#ide-zoom-reset-btn');
  await page.click('#ide-fit-graph-btn');
  for (const width of [1920,1280]) {
    await page.setViewportSize({width,height:width * 9 / 16});
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    const clipped = await page.locator('#ide-graph-canvas').evaluate(canvas => {
      const b = canvas.getBoundingClientRect();
      return [...canvas.querySelectorAll('.runtime-ide-node')].filter(node => {
        const r = node.getBoundingClientRect();
        return r.top < b.top || r.left < b.left || r.bottom > b.bottom || r.right > b.right;
      }).map(n => n.dataset.nodeId);
    });
    assert.deepEqual(clipped, []);
    assert.ok(await page.locator('#ide-graph-canvas').evaluate(c =>
      c.scrollWidth <= c.clientWidth + 1 && c.scrollHeight <= c.clientHeight + 1), 'Fit should not leave phantom scroll space');
  }
});

test('File and Graph commands fill their rows', async t => {
  const page = await open(t);
  for (const name of ['File', 'Graph']) {
    const menu = page.locator('.wb-menus details').filter({has:page.getByText(name,{exact:true})});
    await menu.locator('summary').click();
    const panel = await menu.locator('.wb-popover').boundingBox();
    for (const button of await menu.locator('button:visible').all()) {
      const row = await button.boundingBox();
      assert.ok(row.x - panel.x < 12 && row.width > panel.width - 24, name + ' has an empty left column');
    }
  }
});

test('Desktop IDE is compact but the safety labels remain readable', async t => {
  const page = await open(t);
  const panel = await page.locator('#ide-workbench').boundingBox();
  assert.ok(Math.abs(panel.height - 1080) < 2 && Math.abs(panel.width - 1920) < 2);
  assert.ok((await page.locator('.wb-bar').boundingBox()).height < 46);
  assert.ok(await page.locator('#ide-canvas-view-hint').evaluate(el =>
    el.clientWidth > 0 && el.scrollWidth <= el.clientWidth + 1), 'Fit percentage must be visible');
  const labels = page.locator('.runtime-draft-safety-item small');
  assert.equal(await labels.count(),6);
  for (const label of await labels.all()) assert.ok((await label.boundingBox()).height >= 11);
});

test('Legend follows the pointer across the scrolled canvas', async t => {
  const page = await open(t);
  await page.click('#ide-zoom-in-btn');
  await page.click('#ide-zoom-in-btn');
  await page.click('#ide-zoom-in-btn');
  const canvas = page.locator('#ide-graph-canvas');
  await canvas.evaluate(el => { el.scrollTop = 200; el.scrollLeft = 200; });
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
  const area = await canvas.boundingBox(), legend = page.locator('[data-edge-legend]');
  const start = await page.locator('[data-edge-legend-drag]').boundingBox();
  await page.mouse.move(start.x+10,start.y+5);
  await page.mouse.down();
  await page.mouse.move(area.x+30,area.y+25,{steps:6});
  await page.mouse.up();
  const end = await legend.boundingBox();
  assert.ok(Math.abs(end.x-area.x-12)<6 && Math.abs(end.y-area.y-12)<6, JSON.stringify({area,end}));
});
