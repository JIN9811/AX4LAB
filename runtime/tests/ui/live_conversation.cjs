// Exercise the shipped Live template and scripts; no request leaves this browser.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright-core');
const render = replay => execFileSync(process.env.AX4LAB_PYTHON || 'python3',['-c',
  'import jinja2; print(jinja2.Environment(loader=jinja2.FileSystemLoader("web/templates")).get_template("planning.html").render(title="Live GUI",replay='+(replay?'True':'False')+'))'
],{encoding:'utf8'});
const html = render(false);
const {graph: runtimeGraph} = JSON.parse(execFileSync(process.env.AX4LAB_PYTHON || 'python3',
  ['-c','import json,sys,yaml; print(json.dumps(yaml.safe_load(sys.stdin)))'],
  {input:fs.readFileSync('graphs/configs/atr_closed_loop.yaml')}));
const runtimeLinks = runtimeGraph.edges.filter(e=>e.metadata?.runtime_edge);
const previewGraph = {
  schema_version:'agent_route_preview.v1', compiler:'langgraph.StateGraph', execution_enabled:false,
  title:'Compression test', itinerary:['idle','equipment','analysis','complete'],
  nodes:['idle','equipment','analysis','complete','error'].map(id=>({id})),
  edges:[
    {source:'equipment',target:'error',when:'timeout',reason:'Missing measurement'},
    {source:'idle',target:'equipment',reason:'Start the test'},
    {source:'equipment',target:'analysis',reason:'Transfer the measured curve'},
    {source:'analysis',target:'complete',reason:'Finish review'}
  ]
};
// Use the real thread and rehearsal routes with no equipment or external services.
function threadServer() {
  const child = require('node:child_process').spawn(process.env.AX4LAB_PYTHON || 'python3',['-u','-c',`
import json,sys,tempfile
from pathlib import Path
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.live_conversation import register
from app.experiment_recipes import register as recipes
with tempfile.TemporaryDirectory() as root:
    app=FastAPI()
    register(app,lambda:SimpleNamespace(_paths=SimpleNamespace(memory_root=Path(root))))
    recipes(app,lambda:None)
    client=TestClient(app,base_url='http://127.0.0.1',client=('127.0.0.1',12345))
    for line in sys.stdin:
        request=json.loads(line)
        r=client.request(**request,headers={'Origin':'http://127.0.0.1'})
        print(json.dumps(dict(status=r.status_code,json=r.json())))
`],{stdio:['pipe','pipe','inherit']});
  const pending=[];
  require('node:readline').createInterface({input:child.stdout}).on('line',line=>pending.shift()(JSON.parse(line)));
  return {close:()=>child.stdin.end(),handle:route=>new Promise(resolve=>{
    const req=route.request();
    pending.push(resolve);child.stdin.write(JSON.stringify({url:new URL(req.url()).pathname,
      method:req.method(),json:req.postDataJSON()})+'\n');
  }).then(data=>route.fulfill(data))};
}
const equation = String.raw`\mathrm{SEA}=\frac{1}{1000m}\int_0^{0.5H_0} F\,d\delta`;
const mathReply = [
  String.raw`질량 $m$과 높이 \(H_0\)를 사용합니다. 응력은 $\sigma_\mathrm{n}=\frac{F}{A_0}$로 계산합니다.`,
  '$$\n' + equation + '\n$$',
  String.raw`힘은 $\mathrm{N}$, 변위는 $\mathrm{mm}$, 질량은 $\mathrm{g}$으로 입력하면 결과는 $\mathrm{J/g}$입니다.`,
].join('\n');
const mathEdges = [
  'Price $10/month ($x$). Price $100 (`$m$`) and $2x$.',
  'Use `$x$`, $10 and $20, not <img src=x>.',
  '```tex\n$not_math$\n```',
  String.raw`Bad $\frac{1}$ and $\href{https://example.org}{link}$; price \$5.`,
  '$$'+ 'x+'.repeat(90)+'y$$',
].join('\n');
assert.ok(!render(true).includes('id="live-chat-page"'));
assert.ok(!render(true).includes('id="orc-brief"'));
(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE, args:['--disable-gpu']});
  try {
    for (const [width,height] of [[1920,1080],[1280,720],[390,844]]) {
      const context = await browser.newContext({viewport:{width,height},reducedMotion:'reduce',serviceWorkers:'block'});
      const page = await context.newPage(), errors = [], posts = [];
      page.on('console',event=>{
        if(['error','warning'].includes(event.type()) && !event.text().includes('409 (Conflict)')) errors.push(event.text());
      });
      page.setDefaultTimeout(3500);
      page.on('pageerror',err => errors.push(err.message));
      const agents = ['orchestrator','design','specimen','vision','manipulation','equipment','analysis','knowledge','bo','guardian'];
      const events = [
        ['equipment','agent_result','Compression test complete'],
        ['equipment','artifact.created','Force and displacement data saved'],
        ['analysis','agent_started','Calculating stress and specific energy absorption'],
      ].map(([agent,event_type,message],i)=>({event_id:'e'+i,agent,stage:agent,run_id:'run',event_type,message,
        ts:new Date(Date.now()-(3-i)*2500).toISOString(),payload:{agent,stage:agent}}));
      const session = {planning_session_id:'example-session',is_running:true,state:{
        mode:'test',run_id:'run',stage:'analysis',loop_count:6,
        mission_name:'Gyroid · Maximize SEA',active_goal:'Maximize specific energy absorption',
        agent_status:Object.fromEntries(agents.slice(1,7).map(id=>[id+'_agent',id==='analysis'?{state:'running'}:{state:'done',success:true}])),
        run_metadata:{planning_cycle_contract:{mode:'test',total_cycles:15},
          run_clock:{run_id:'run',started_at:new Date(Date.now()-9345000).toISOString()},
          latest_orchestrator_control_plane:{stage:'analysis',next_action:{next_stage:'knowledge'}}}},
        messages:[],message_total:0,attachment_options:{available:true, provider:'vllm', model:'Local model',local_recall:true,
          route_revision:'a'.repeat(64),formats:{'.txt':{mime_type:'text/plain',max_bytes:16384}}}};
      let gate = false, releaseChat, memoryEnabled = false;
      const store=threadServer();
      const stubEvents=()=>{window.EventSource=class extends EventTarget {
        constructor(url){super();if (url.includes('/api/events/stream')) window.testStream=this;queueMicrotask(()=>this.onopen?.());}
        close(){this.closed=true}
      };};
      await page.addInitScript(stubEvents);
      const intercept=route=>{
        const req=route.request(),url=new URL(req.url()),p=url.pathname;
        if(url.origin!=='http://127.0.0.1')return route.abort();
        if(p==='/live')return route.fulfill({contentType:'text/html',body:html});
        if(p.startsWith('/static/')){
          const file=path.resolve('web','.'+p);
          if(file.startsWith(path.resolve('web/static')+path.sep)&&fs.existsSync(file))return route.fulfill({path:file});
        }
        if(p==='/api/planning/session')return route.fulfill({json:session});
        if(p==='/api/graphs/'+runtimeGraph.id)return route.fulfill({json:{graph:runtimeGraph}});
        if(p==='/api/planning/chat/threads'||p.startsWith('/api/planning/recipes'))return store.handle(route);
        if(p==='/api/runtime/agent-manifests')return route.fulfill({json:{agents:agents.map(id=>({id}))}});
        if(p==='/api/devices/state')return route.fulfill({json:{system_resources:{
          updated_at:new Date().toISOString(),gpu:{aggregate:{utilization_percent:36}},ram:{used_gb:61,total_gb:128}}}});
        if(p==='/api/runs/run/approvals')return route.fulfill({json:{
          pending:gate?[{approval_id:'gate-7',stage:'analysis',title:'Review analysis'}]:[]}});
        if(p==='/api/runs/run/approvals/gate-7/resolve'){
          posts.push({p,body:req.postDataJSON()});gate=false;
          return route.fulfill({json:{ok:true,approval_id:'gate-7',run_id:'run',pending:[]}});
        }
        if(p==='/api/runs/run/events'||p==='/api/events/recent')return route.fulfill({json:{events}});
        if(p==='/api/planning/bootstrap')return route.fulfill({json:{ok:true,session}});
        if(p==='/api/planning/chat/memory') {
          const action=req.postDataJSON().action;
          if(action==='enable'||action==='disable')memoryEnabled=action==='enable';
          return route.fulfill({json:{enabled:memoryEnabled,revision:memoryEnabled?'b'.repeat(32):'',items:[]}});
        }
        if(req.method()==='POST'&&p.startsWith('/api/planning/')){
          const body=req.postDataJSON();
          posts.push({p,body});
          if(p.endsWith('/brief')) {
            if(posts.filter(x=>x.p===p).length===1) {
              return req.frame().page().evaluate(s=>{
                ORCReview.render({...s,route_design_activity:'checking_transitions',route_design_build:[
                  {op:'add_node',stage:'equipment'}, {op:'add_node',stage:'analysis'},
                  {op:'connect',source:'equipment',target:'analysis'}]});
                ORCReview.render(s);
              },{...session.state,planning_session_id:session.planning_session_id}).then(
                ()=>route.fulfill({status:409,json:{detail:'Try review again'}}));
            }
            const revision=body.alternative_to?2:1;
            session.state.pending_request={purpose:'route_design',pending_id:'id'+revision,request:{draft:{
              kind:'plan',language:'en',summary:'Compare the specimens',revision,stages:[],transitions:[],
              authored_graph:previewGraph,
              digest:String(revision).repeat(64),setup_revision:3,
              brief_fields:{goal:body.goal,conditions:body.conditions,references:body.references,unknowns:body.unknowns},
              planning_brief:{initial_request:'Goal: '+body.goal+'\nConditions: '+body.conditions,clarifications:[]}
            }}};
            return route.fulfill({json:{ok:true,session}});
          }
          if(p.endsWith('/validate'))return route.fulfill({json:{...body,execution_enabled:false,holds:['installed_graph'],
            conditions_digest:session.state.route_design_stale?'d'.repeat(64):'c'.repeat(64),
            author_ms:250,validation_ms:8,package_digest:'f'.repeat(64),task_digest:'a'.repeat(64),stage_path:['equipment','analysis'],
            revision:session.state.pending_request.request.draft.revision,metrics:[{metric:'peak_force_n',unit:'N'}],
            capabilities:{equipment:{owner:'equipment_agent',operations:[],inputs:[],outputs:[],evidence_inputs:[],evidence_outputs:[]}},
            setup:[{field:'cell_size_bounds_mm',owner:'bo_agent',requested:[6,8],observed:[5,10],
              units:'mm',status:'different'}],clarifications:0,provider:'vllm',graph_compiled:true,installed_match:false}});
          if(p==='/api/planning/chat'){
            if(body.message==='Math edge cases')return route.fulfill({json:{answer:mathEdges}});
            if(body.message==='SEA units')return route.fulfill({json:{answer:mathReply,
              card:{kind:'plan',goal:'Compare $m$',steps:['Calculate \\['+equation+'\\]']}}});
            if(body.lookup) return route.fulfill({json:{answer:'One publication [1].',
              evidence:{kind:'papers',query:body.lookup.query,status:'ok',items:[
                {title:'Cell mechanics',year:'2025',provider:'Crossref',level:'abstract',
                 snippet:'<script>no()</script>',doi:'10.1000/abc',url:'https://doi.org/10.1000/abc'}]}}});
            if(body.message==='Compare our run with publications')return route.fulfill({json:{
              answer:'Review terms.',search_offer:{kind:'papers', query:'cell design'}}});
            if(body.message==='Change settings'||body.message==='실험 실행해')return route.fulfill({json:{
              answer:'Draft only.',handoff:{destination:body.message==='Change settings'?'system':'orc',draft:body.message}}});
            if(body.message==='missing')return route.fulfill({json:{answer:'Which temperature?',
              card:{kind:'clarify',goal:'Compare',missing:'conditions'}}});
            if(body.message==='brief'||body.message==='Lunch at 12. Compare papers at 25 °C.')
              return route.fulfill({json:{answer:'Review your study.',
              card:{kind:'brief',goal:'Compare',conditions:'25 °C'}}});
            if(body.message==='plan')return route.fulfill({json:{answer:'Proposed steps.',
              card:{kind:'plan',goal:'Plan',steps:['Measure','<em>Compare</em>']}}});
            if(body.message==='slow chat')return new Promise(resolve=>{
              releaseChat=()=>resolve(route.fulfill({json:{answer:'slow answer'}}));
            });
            if(body.message==='reject')return route.fulfill({status:409,json:{detail:'Retry safely'}});
            return route.fulfill({json:{answer:body.mode==='system'?'Check $m^2$':'A <script>literal</script> reply',...(body.mode==='system'?{
              proposal:{id:'sample',digest:'a'.repeat(64),diff:'- #ffffff\n+ #eeeeee',base:'123',file:'web/static/bo_visualization.js',test:'bo_visualization.test.cjs'}}:{})}});
          }
          if(p.endsWith('/apply') && width!==390){
            const file='web/static/bo_visualization.js';
            const digest=require('node:crypto').createHash('sha256').update(fs.readFileSync(file)).digest('hex');
            return route.fulfill({json:{applied:true,file,content_sha256:width===1920?digest:'0'.repeat(64)}});
          }
          return route.fulfill({json:{ok:true,session,applied:true}});
        }
        return route.fulfill({json:{}});
      };
      await context.route('**/*',intercept);
      const shot = async name => {
        if(process.argv[2])await page.screenshot({path:path.join(process.argv[2],name+'-'+width+'.png')});
      };
      try {
        await page.goto('http://127.0.0.1/live');
        await page.locator('#live-boot-cover').waitFor({state:'hidden'});
        assert.equal(await page.title(),'Live GUI');
        assert.equal(new URL(page.url()).pathname,'/live');
        const pick = id => page.locator(id);
        const chat = pick('#conversation-text'), orc = pick('#planning-message-input');
        const mode = name => pick('[data-conversation-mode="'+name+'"]').click();
        const frame = () => page.evaluate(()=> ['.live-runtime-header','.live-agent-binder','.mission-status-bar','.runtime-dock'].map(sel=>{
          const {x,y,width,height}=document.querySelector(sel).getBoundingClientRect();
          return [x,y,width,height];
        }));
        const original = await frame();
        if (width > 760) {
          const header = await page.evaluate(() => {
            const frame = document.querySelector('.frame-identity');
            const nodes = ['#live-experiment-name','#live-mode','#planning-chat-status']
              .map(selector => frame.querySelector(selector));
            const saved = nodes.map(el => [el.textContent, el.className, el.hidden]);
            const [name,mode,status] = nodes;
            name.textContent = 'Long compression experiment · '.repeat(12);
            mode.textContent = 'Live';
            status.hidden = false;
            status.className = 'badge warning';
            status.textContent = 'STREAM';
            const line = document.createRange();
            line.selectNodeContents(status);
            const middle = rect => rect.top + rect.height / 2;
            const inside = Math.abs(middle(line.getBoundingClientRect()) - middle(mode.getBoundingClientRect())) < 2 &&
              status.scrollWidth <= status.clientWidth && status.clientWidth > 0 &&
              status.getBoundingClientRect().right <= frame.getBoundingClientRect().right + 1 &&
              name.getBoundingClientRect().right < mode.getBoundingClientRect().left;
            nodes.forEach((el,i) => { [el.textContent, el.className, el.hidden] = saved[i]; });
            return inside;
          });
          assert.ok(header, 'STREAM must be centered and only the experiment title may shrink');
        }
        await pick('#conversation-history:not([disabled])').waitFor();
        await pick('#conversation-history').click();
        await pick('#thread-dialog[open]').waitFor();
        assert.ok(await pick('#btn-live-safe-stop').evaluate(node=>{
          const r=node.getBoundingClientRect();
          return node.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }), 'History must not intercept the emergency control');
        await pick('#thread-close').click();
        await pick('#conversation-brief').click();
        const recipe=pick('#experiment-recipe');
        await recipe.locator(':scope > summary').click();
        await recipe.locator('[name=route]').selectOption('transfer');
        await recipe.locator('button[type=submit]').click();
        await recipe.locator('[data-result]').getByText('200 N',{exact:true}).waitFor();
        assert.equal(await recipe.locator('[data-trace] li').count(),6);
        assert.ok(await recipe.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await shot('rehearsal');
        if (width===1920 && process.env.AX4LAB_TUTORIAL_SHOT)
          await page.screenshot({path:process.env.AX4LAB_TUTORIAL_SHOT});
        const [file]=await Promise.all([page.waitForEvent('download'),recipe.locator('[data-export]').click()]);
        // A graph edit can remove an operation after the initial catalog request.
        await page.route('**/api/planning/recipes/rehearse', route=>route.fulfill({json:{
          status:'blocked',trace:[],stages:{lab_perception:'vision',specimen_transfer:'manipulation',
            utm_compression_cycle:'equipment',utm_measurement_analysis:'analysis',guardian_decision:'guardian'},
          issues:[{operation:'placement_verification',action:'Check module',href:'/ide'}]
        }}),{times:1});
        await recipe.locator('button[type=submit]').click();
        await recipe.locator('[data-result]').getByText('Blocked',{exact:true}).waitFor();
        assert.match(await recipe.locator('[data-path]').innerText(), /Missing: placement_verification/);
        assert.match(await recipe.locator('[data-result]').innerText(), /placement verification/);
        assert.ok(await recipe.locator('[data-export]').isDisabled());
        await recipe.locator('[name=metric]').selectOption('specific_energy_absorption_j_per_g');
        assert.ok(await recipe.locator('[data-export]').isDisabled());
        await recipe.locator('[name=mass_g]').fill('10');
        await recipe.locator('button[type=submit]').click();
        await recipe.locator('[data-result]').getByText('0.1 J/g',{exact:true}).waitFor();
        assert.doesNotMatch(await recipe.locator('[data-path]').innerText(), /Missing/);
        page.once('dialog',dialog=>dialog.accept());
        await recipe.locator('[data-document]').setInputFiles(await file.path());
        await recipe.locator('[data-result]').getByText('200 N',{exact:true}).waitFor();
        assert.equal(await recipe.locator('[name=metric]').inputValue(),'peak_force_n');
        await recipe.locator('[data-to-brief]').click();
        assert.match(await pick('#orc-brief [name=goal]').inputValue(), /peak_force_n/);
        assert.match(await pick('#orc-brief [name=conditions]').inputValue(), /20 mm/);
        assert.doesNotMatch(await pick('#orc-brief [name=conditions]').inputValue(), /200 N/);
        assert.equal(posts.filter(x=>x.p.endsWith('/brief')).length,0);
        await pick('#orc-brief [name=goal]').fill('');
        await pick('#orc-brief [name=conditions]').fill('');
        await recipe.locator(':scope > summary').click();
        await pick('#conversation-brief').click();
        if(width===1920){
          const saved=()=>page.waitForFunction(()=>document.querySelector('#thread-state').textContent==='Saved');
          await chat.fill('What is the design goal?');
          await chat.press('Enter');
          await pick('#conversation-chat-log .conversation-reply').waitFor();
          await pick('#conversation-brief').click();
          const briefFields={goal:'Check samples',conditions:'dry',references:'record',unknowns:'material'};
          for(const [key,value] of Object.entries(briefFields))await pick('#orc-brief [name='+key+']').fill(value);
          await saved();
          const second=await browser.newContext();
          await second.route('**/*',intercept);
          const other=await second.newPage();
          await other.addInitScript(stubEvents);
          await other.goto('http://127.0.0.1/live');
          await other.locator('.conversation-user').getByText('What is the design goal?',{exact:true}).waitFor({timeout:5000});
          assert.equal(posts.filter(x=>x.p==='/api/planning/chat').length,1);
          for(const [key,value] of Object.entries(briefFields))
            assert.equal(await other.locator('#orc-brief [name='+key+']').inputValue(),value);
          await other.locator('#conversation-text').fill('a different draft');
          await other.waitForFunction(()=>document.querySelector('#thread-state').textContent==='Saved');
          await second.close();
          await chat.fill('conflicting local draft');
          await pick('#conversation-history[data-warning=true]').waitFor();
          await pick('#conversation-history').click();
          await pick('#thread-copy').click();
          await pick('#thread-list > div:nth-child(2)').waitFor();
          await shot('history');
          await pick('#thread-temp').click();
          assert.equal(await chat.inputValue(),'');
          assert.equal(await chat.isEditable(),true);
          await chat.fill('unsaved thought');
          await page.reload();
          await pick('#live-boot-cover').waitFor({state:'hidden'});
          await page.waitForFunction(()=>document.querySelector('#conversation-text').value==='conflicting local draft');
          await pick('#conversation-history').click();
          await pick('#thread-new').click();
          await page.waitForFunction(()=>!document.querySelector('#conversation-text').readOnly);
          assert.equal(await pick('#conversation-chat-log .conversation-reply').count(),0);
          await chat.fill('password: test-only');
          await pick('#conversation-history[data-warning=true]').waitFor();
          await chat.fill('valid next draft');
          assert.match(errors.shift(),/422 \(Unprocessable Entity\)/);
          await page.waitForFunction(()=>document.querySelector('#thread-state').textContent==='Saved',null,{timeout:2200});
          await chat.fill('');
          posts.length=0;
        }
        if(width>760) {
          const brand=pick('.live-runtime-title');
          const title=brand.locator('h1');
          assert.match(await brand.locator('.eyebrow').evaluate(n=>getComputedStyle(n).maskImage),/ax4lab-logo-transparent/);
          assert.equal(await title.evaluate(n=>getComputedStyle(n).color),'rgb(199, 211, 227)','SSE alone must not light LIVE');
          if(width===1920) assert.equal(await title.evaluate(n=>getComputedStyle(n).fontSize),'23px');
          await page.evaluate(()=>setChatStatus('READY','idle'));
          assert.equal(await title.evaluate(n=>getComputedStyle(n).color),'rgb(103, 212, 255)');
          assert.ok(await brand.evaluate(n=>n.scrollWidth<=n.clientWidth+1),'Wordmark must fit the rail');
        }
        await page.evaluate(()=>{markLiveStreamState('live'); markLiveSyncError(new Error('sync test'));setChatStatus('ERROR','warning');});
        assert.equal(await pick('#live-connection').innerText(),'Sync issue');
        assert.doesNotMatch(await pick('.frame-identity').innerText(),/Issue/);
        if(width>760) assert.equal(await pick('.live-runtime-title h1').evaluate(n=>getComputedStyle(n).color),'rgb(199, 211, 227)');
        assert.equal(await pick('#live-fault-chip').isVisible(),false,'Unknown is not a second fault');
        await page.evaluate(()=>markLiveSyncRefreshStart());
        assert.equal(await pick('#live-connection').innerText(),'Sync issue','Do not flash Connected on retry');
        await page.evaluate(()=>markLiveSyncComplete());
        assert.equal(await pick('#live-connection').innerText(),'Connected');
        assert.doesNotMatch(await pick('.frame-identity').innerText(),/Issue/);
        await page.evaluate(()=>setChatStatus('READY','idle'));
        if(width>760) assert.equal(await pick('.live-runtime-title h1').evaluate(n=>getComputedStyle(n).color),'rgb(103, 212, 255)');
        const reports=pick('#live-agent-binder-list [data-agent-id="orchestrator"]');
        const entry=pick('.live-agent-binder #live-tab-chat');
        assert.equal(await chat.isVisible(),true,'Live should open directly in Chat');
        assert.equal(await entry.getAttribute('aria-pressed'),'true');
        if(width>760) assert.ok((await entry.boundingBox()).y < (await pick('.binder-title-inline').boundingBox()).y);
        // Endpoint/attachment notices should never take space in a tools row.
        await page.evaluate(example=>{
          const unavailable={...example,attachment_options:{available:false,reason:'Waiting for the Live session.'}};
          LiveChatAttachment.sync(unavailable);
          LiveConversation.sync(unavailable);
        },session);
        const waiting=await pick('#conversation-feedback').boundingBox();
        const waitingBox=await pick('#conversation-compose').boundingBox();
        assert.ok(waiting.y+waiting.height < waitingBox.y);
        for(const name of ['system','orc']) {
          await mode(name);
          const notice=await pick(name==='orc'?'#live-chat-file-status':'#conversation-feedback').boundingBox();
          const box=await pick(name==='orc'?'.live-message-composer':'#conversation-compose').boundingBox();
          assert.deepEqual(notice,waiting,'Waiting status moved between modes');
          assert.deepEqual(box,waitingBox,'Waiting status resized the composer');
          await shot('waiting-'+name);
        }
        await page.evaluate(example=>{LiveChatAttachment.sync(example);LiveConversation.sync(example);},session);
        await mode('chat');
        await reports.click();
        const setup=pick('#live-experiment-setup-panel');
        const expand=pick('#live-report-toolbar [data-report-action="toggle_chat"]');
        assert.ok(await pick('#live-report-panel').isVisible() && await setup.isVisible(),'ORC opens the report and Experimental Setup');
        assert.equal(await orc.isVisible(),false);
        assert.ok((await pick('.live-agent-binder').boundingBox()).width >= original[1][2]-1,'Setup must not shrink the agent list');
        await shot('setup-default');
        await expand.click();
        assert.ok(await orc.isVisible() && !await setup.isVisible());
        assert.ok(await pick('.live-chat-header #live-chat-target').isVisible());
        assert.ok(await pick('.live-chat-header #live-chat-mode').isVisible());
        const strip=await pick('.live-chat-context-strip').boundingBox();
        for (const item of ['#live-chat-mode','#live-chat-target','#btn-live-chat-collapse']) {
          const rect=await pick(item).boundingBox();
          assert.ok(rect.y+rect.height<=strip.y+1,item+' overlaps the chat context');
        }
        assert.equal(await pick('#btn-planning-send').innerText(),'Send');
        await orc.fill('retain draft');
        await page.evaluate(()=>renderLiveRuntime(liveLastSession));
        assert.ok(await orc.isVisible(),'Session refresh must not close the runtime chat');
        await shot('expanded-chat');
        await pick('#btn-live-chat-collapse').click();
        assert.ok(await setup.isVisible() && !await orc.isVisible());
        assert.equal(await orc.inputValue(),'retain draft');
        await expand.click();
        assert.equal(await orc.inputValue(),'retain draft');
        await orc.fill('');
        await pick('#btn-live-chat-collapse').click();
        const dock = pick('#btn-live-bottom-collapse');
        assert.equal(await dock.getAttribute('aria-expanded'),'false','Dock should start closed');
        assert.equal(await pick('.live-dock-tabs').isVisible(),false);
        await dock.click();
        assert.equal(await pick('.live-dock-tabs').isVisible(),true);
        await dock.click();
        assert.equal(await pick('#live-mission-progress-slim').isVisible(),true);
        assert.equal(await pick('.live-quick-action:visible').count(),0);
        const summary=pick('.live-runtime-header');
        if (width>760) {
          assert.match(await summary.innerText(), /AX4LAB\s+LIVE/i);
          assert.equal(await summary.locator('.live-runtime-title svg').count(),0);
          const brand=await pick('.live-runtime-title').boundingBox();
          assert.ok(Math.abs(brand.x-original[1][0])<1 && Math.abs(brand.width-original[1][2])<1,
                    'LIVE area should follow the binder column');
          assert.deepEqual(await summary.evaluate(header => {
            const title = getComputedStyle(header.querySelector('.live-runtime-title'));
            const metrics = getComputedStyle(header.querySelector('.mission-status-bar'));
            return [getComputedStyle(header).backgroundColor === getComputedStyle(document.querySelector('.live-agent-binder')).backgroundColor,
                    title.borderRightWidth, title.borderTopWidth, metrics.borderLeftWidth];
          }), [true, '1px', '0px', '0px'], 'LIVE and metrics should share one surface with one divider');
        }
        assert.match(await summary.innerText(), /Gyroid · Maximize SEA/i, 'Header lost the experiment identity');
        assert.doesNotMatch(await summary.innerText(),/S:analysis|A:ANL|\bReady\b/i);
        if (width<=760) {
          assert.ok(original[0][3]<=80,'Mobile header should fit in two short rows');
          for(const id of ['#live-mode','#live-runtime-clock','#live-resource-chip']) assert.equal(await pick(id).isVisible(),false);
          for (const id of ['#live-experiment','#btn-live-safe-stop','#planning-cycle-label','#live-connection']) assert.equal(await pick(id).isVisible(),true);
        }
        await pick('#live-experiment').click();
        await pick('#live-run-details').getByText(session.state.active_goal,{exact:true}).waitFor();
        const details = await pick('#live-run-details').boundingBox();
        const anchor = await pick('#live-experiment').boundingBox();
        assert.ok(details.x>=0 && details.x+details.width<=width && details.y>=original[0][1]+original[0][3]);
        if(width>760) assert.ok(Math.abs(details.x-anchor.x)<1,'Experiment details must follow the experiment label, not cover the agent rail');
        assert.equal(await pick('#planning-stage-label').isVisible(),true);
        assert.equal(await pick('#live-runtime-clock').isVisible(),true);
        await shot('experiment');
        await page.keyboard.press('Escape');
        await page.mouse.move(1,1);
        assert.equal(await pick('#live-run-details').isVisible(),false);
        await page.waitForFunction(()=>document.querySelector('#live-resource-chip').textContent.includes('36%'));
        for(const selector of ['#live-resource-chip','#live-experiment','#live-runtime-clock','.status-running .binder-status-chip']) {
          const element=pick(selector);
          if(await element.isVisible()) assert.ok(await element.evaluate(n=>n.scrollWidth<=n.clientWidth+1),selector+' is clipped');
        }
        if(width>=1100) {
          const heading = await pick('.live-view-heading').boundingBox();
          for (const selector of ['#live-center-title']) {
            const box = await pick(selector).boundingBox();
            assert.ok(box.y>=heading.y-1 && box.y+box.height<=heading.y+heading.height+1, selector+' is clipped');
          }
        }
        await shot('dashboard');
        await pick('#live-tab-chat').click();
        await shot('chat');
        if(process.argv[2])await summary.screenshot({path:path.join(process.argv[2],'header-'+width+'.png')});
        assert.deepEqual((await frame()).slice(0,width>1099?4:3),original.slice(0,width>1099?4:3),
                         'Chat must stay inside the workspace, outside header and binder');
        assert.equal(await pick('#live-cycle-meter').getAttribute('value'),'7');
        assert.equal(await pick('#live-cycle-meter').getAttribute('max'),'15');
        const cycleCase = async contract => page.evaluate(({snapshot,contract})=>{
          snapshot.state.run_metadata.planning_cycle_contract=contract;
          applyPlanningSession(snapshot);
        },{snapshot:session,contract});
        await cycleCase({mode:'live',total_cycles:5000});
        assert.equal(await pick('#planning-cycle-label').textContent(),'Cycle 7/5000');
        assert.equal(await pick('#live-cycle-meter').getAttribute('max'),'5000');
        await cycleCase({mode:'live',unlimited:true});
        assert.match(await pick('#planning-cycle-label').textContent(),/7\s*\/\s*∞/);
        assert.equal(await pick('#live-cycle-meter').isVisible(),false);
        await cycleCase({mode:'live'});
        assert.equal(await pick('#planning-cycle-label').textContent(),'Cycle 7');
        await page.evaluate(()=>{
          window.AX4LABLiveFrame.connection('live','error','-');
          document.getElementById('live-fault-chip').className='runtime-chip warning';
        });
        const headerRect=await summary.boundingBox();
        for(const id of ['#live-connection','#live-fault-chip']) {
          const r=await pick(id).boundingBox();
          assert.ok(r.y>=headerRect.y && r.y+r.height<=headerRect.y+headerRect.height,'Clipped header warning: '+id);
        }
        await cycleCase(session.state.run_metadata.planning_cycle_contract);
        await page.evaluate(()=>window.AX4LABLiveFrame.connection('live','ok','now'));
        assert.equal(await pick('.live-agent-binder').isVisible(),true);
        const attention = await pick('.binder-attention-tab').boundingBox();
        assert.ok(attention.x+attention.width<=original[1][0]+original[1][2]+1,'Attention button out of bounds');
        assert.equal(await pick('.live-runtime-header #live-pages').count(),0);
        if(width>=1100) {
          const bounds = await pick('#live-chat-page').boundingBox();
          assert.ok(bounds.x>=original[1][0]+original[1][2]);
        }
        const stop = await pick('#btn-live-safe-stop').boundingBox();
        assert.ok(stop && stop.width >= 60 && stop.height >= 30 && stop.x >= 0 && stop.x+stop.width <= width,
                  'Stop control is clipped: ' + JSON.stringify(stop));
        assert.equal(await pick('.live-center-panel').isVisible(),false);
        const composer = await pick('#conversation-compose').boundingBox();
        const panel = await pick('#live-chat-page').boundingBox();
        const checkThread = async selector => {
          const inset = await pick(selector).evaluate(node => {
            const style = getComputedStyle(node);
            return Math.max(parseFloat(style.paddingLeft), parseFloat(style.paddingRight));
          });
          assert.ok(Math.abs(inset - (panel.width-composer.width)/2) <= 16, selector+' does not line up with the composer: '+inset);
        };
        assert.ok(Math.abs(composer.width-Math.min(1180,panel.width-(width>760?38:18)))<1, 'Unexpected thread width '+composer.width);
        assert.ok(Math.abs(composer.x+composer.width/2-panel.x-panel.width/2)<1, 'Uncentered conversation');
        const outline = async bubble => {
          const border=await bubble.evaluate(el=>getComputedStyle(el).borderTop);
          assert.doesNotMatch(border,/none|transparent|rgba\(0, 0, 0, 0\)/,'Missing message outline: '+border);
          return border;
        };
        await checkThread('#conversation-chat-log');
        const sendBox = await pick('#conversation-send').boundingBox();
        const aligned=async (surface,send)=>{
          for(const [selector,reference] of [[surface,composer],[send,sendBox]]) {
            const rect=await pick(selector).boundingBox();
            for(const key of ['x','y','width','height']) assert.ok(Math.abs(rect[key]-reference[key])<1,
              selector+' '+key+' drift: '+JSON.stringify({rect,reference}));
          }
        };
        assert.ok((await chat.boundingBox()).height>=56);
        assert.equal(await chat.evaluate(el=>getComputedStyle(el).cursor),'text');
        assert.equal(await pick('#conversation-chat-log h2').evaluate(el=>getComputedStyle(el).cursor),'default');
        for (const kind of ['chat','orc','system']) {
          await mode(kind);
          const input=kind==='orc'?orc:chat;
          const ideas=pick('#live-chat-page .conversation-ideas:visible button');
          assert.ok(await ideas.count()>0);
          for(const idea of await ideas.all()) {
            await input.fill('');
            await idea.click();
            assert.ok((await input.inputValue()).trim());
            assert.doesNotMatch(await input.inputValue(),/gyroid|honeycomb|compression|guardian_gate|live_boot|experiment/i);
          }
          await input.fill('');
        }
        assert.equal(posts.length,0);
        await aligned('#conversation-compose','#conversation-send');
        await checkThread('#conversation-system-log');
        await mode('chat');
        await chat.fill('draft');
        await mode('orc');
        assert.equal(await pick('#conversation-runtime .conversation-empty').isVisible(),true);
        await aligned('.live-message-composer','#btn-planning-send');
        const choose=async (id,value)=>{
          const trigger=pick('#'+id+'-trigger');
          await trigger.click();
          const menu=pick('#'+id+'-menu');
          const r=await menu.boundingBox();
          assert.ok(r.y>=0 && r.x>=0 && r.x+r.width<=width && r.y+r.height<=(await trigger.boundingBox()).y,'Menu should open upwards inside viewport');
          if(value==='design') await shot('picker');
          await menu.locator('[data-value="'+value+'"]').click();
          assert.equal(await menu.isVisible(),false);
        };
        await choose('live-chat-mode','command');
        assert.equal(await pick('#live-chat-mode').inputValue(),'command');
        await choose('live-chat-mode','ask');
        await pick('#live-chat-mode-trigger').press('ArrowUp');
        await page.keyboard.press('ArrowDown');
        await page.keyboard.press('Escape');
        assert.equal(await pick('#live-chat-mode-menu').isVisible(),false);
        assert.equal(await pick('#live-chat-mode').inputValue(),'ask');
        const box=await pick('.live-message-composer').boundingBox();
        assert.ok(Math.abs(box.width-composer.width)<2 && Math.abs(box.x-composer.x)<2,'ORC input is misaligned');
        await pick('#live-session-context summary').click();
        assert.equal(await pick('#live-chat-context-strip').isVisible(),true);
        await pick('#live-session-context summary').click();
        await shot('orc');
        const welcome=pick('#conversation-runtime .conversation-empty');
        assert.doesNotMatch(await welcome.innerText(),/[가-힣]/);
        assert.doesNotMatch(await pick('#live-chat-file-pick').getAttribute('aria-label'),/[가-힣]/);
        await choose('live-chat-target','design');
        assert.equal(await page.evaluate(()=>collectPlanningPayload('Check').constraints.live_chat_target_resolved),'design');
        await choose('live-chat-target','orchestrator');
        await welcome.getByText('Review setup').click();
        assert.match(await orc.inputValue(),/setup/);
        assert.equal(posts.length,0);
        const greeting={role:'orchestrator',ok:true,bootstrap:true,content:'Welcome, researcher!\n\n안녕하세요.'};
        await page.evaluate(msg=>renderPlanningMessageDom([msg]),greeting);
        assert.match(await welcome.innerText(),/Welcome, researcher!/);
        assert.doesNotMatch(await welcome.innerText(),/안녕/);
        await page.evaluate(msg=>renderPlanningMessages([msg,{role:'operator',content:'Question'}]),greeting);
        assert.equal(await welcome.isVisible(),false);
        assert.match(await pick('#planning-chat-log').innerText(),/Question/);
        await checkThread('#planning-chat-log');
        const group=pick('#planning-chat-log .planning-agent-chat-group').first();
        if (await group.locator('.planning-agent-chat-hide').isVisible()) await group.locator('.planning-agent-chat-hide').click();
        const collapsedBorder=await outline(group);
        await group.locator('.planning-agent-chat-open').click();
        await group.locator('.planning-agent-chat-hide').waitFor();
        const messageBox = await pick('#planning-chat-log .planning-chat-operator-direct').boundingBox();
        assert.ok(messageBox.width < box.width * .65, 'A short ORC question should fit its text like Chat');
        const avatar = await group.locator('.planning-agent-chat-meta .planning-agent-chat-icon').first().boundingBox();
        assert.ok(avatar.width <= 20 && avatar.height <= 20, 'ORC should have a compact inline logo');
        assert.equal(await pick('#planning-chat-log').evaluate(n=>getComputedStyle(n).rowGap),
                     await pick('#conversation-chat-log').evaluate(n=>getComputedStyle(n).rowGap));
        await shot('orc-open');
        assert.equal(await outline(group),collapsedBorder);
        await group.locator('.planning-agent-chat-hide').click();
        assert.equal(await outline(group),collapsedBorder);
        await outline(pick('#planning-chat-log .planning-chat-operator-direct').first());
        await page.evaluate(eq=>renderPlanningMessageDom([
          {role:'operator',content:'Keep $m$'},
          {role:'orchestrator',ok:true,content:'Result:\n\\[\n'+eq+'\n\\]'},
        ]),equation);
        assert.equal(await pick('#planning-chat-log .message-content math mfrac').count(),1,'ORC should typeset multiline LaTeX');
        assert.equal(await pick('#planning-chat-log .operator math').count(),0);
        await page.evaluate(()=>renderPlanningMessageDom([]));
        await orc.fill('runtime draft');
        await shot('runtime');
        assert.equal(await pick('.live-chat-panel').evaluate(el=>getComputedStyle(el).opacity),'1');
        const barBounds = await pick('.conversation-bar').boundingBox();
        const runtimeBounds = await pick('#conversation-runtime').boundingBox();
        assert.ok(runtimeBounds.y >= barBounds.y+barBounds.height-0.5, 'ORC panel covers the mode selector');
        assert.equal(await pick('.live-quick-action:visible').count(),0);
        for (const id of ['#live-chat-target-trigger','#live-chat-mode-trigger','#btn-planning-send','#btn-live-safe-stop']) {
          assert.ok(await pick(id).evaluate(el=>{
            const r=el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
          }),id+' is covered');
        }
        await reports.click();
        assert.equal(await pick('.live-center-panel').isVisible(),true);
        assert.ok(await setup.isVisible(),'Re-entering ORC must open Setup, not the last chat layout');
        assert.equal(await orc.inputValue(),'runtime draft');
        await pick('#live-tab-chat').click();
        await mode('chat');
        assert.equal(await chat.inputValue(),'draft');
        await chat.press('Shift+Enter');
        await chat.dispatchEvent('keydown',{key:'Enter',isComposing:true});
        assert.equal(posts.length,0);
        await chat.fill('start');
        await pick('#conversation-chat-file').setInputFiles({name:'sample.txt',mimeType:'text/plain',buffer:Buffer.from('hello')});
        await chat.press('Enter');
        await pick('#conversation-chat-log').getByText('A <script>literal</script> reply').waitFor();
        assert.equal(posts[0].p,'/api/planning/chat');
        assert.equal(posts[0].body.attachment.filename,'sample.txt');
        const log=pick('#conversation-chat-log');
        await outline(log.locator('.conversation-user'));
        await outline(log.locator('.conversation-reply'));
        await shot('answer');
        await log.locator('.conversation-reply').evaluate(el=>el.style.minHeight='1500px');
        await log.evaluate(el=>el.scrollTop=184);
        await reports.click();
        await pick('#live-tab-chat').click();
        assert.equal(await log.evaluate(el=>el.scrollTop),184);
        await log.locator('.conversation-reply').evaluate(el=>el.style.minHeight='');
        await chat.fill('reject');
        await chat.press('Enter');
        await page.getByText('Retry safely').waitFor();
        assert.equal(await chat.inputValue(),'reject');
        await mode('system');
        assert.equal(await chat.inputValue(),'');
        await shot('system-empty');
        await chat.fill('change the fill color in bo_visualization.js');
        await chat.press('Enter');
        const apply=page.getByRole('button',{name:'Apply to main'});
        await apply.waitFor();
        assert.equal(await pick('#conversation-system-log .conversation-reply math msup').count(),1);
        await outline(pick('#conversation-system-log .conversation-reply'));
        await shot('system');
        assert.equal(posts.length,3);
        page.once('dialog',d=>d.dismiss());
        await apply.click();
        assert.equal(posts.length,3);
        page.once('dialog',d=>d.accept());
        await apply.click();
        await page.getByText('Applied to main').waitFor();
        await page.getByText(width===1920?'Served file matches':width===390?'Served version not verified':
          'Served file differs',{exact:false}).waitFor({timeout:2000});
        assert.equal(posts[3].p,'/api/planning/chat/apply');
        await mode('orc');
        await pick('#btn-planning-send').click();
        await page.waitForFunction(()=>document.getElementById('planning-message-input').value==='');
        assert.equal(posts.at(-1).p,'/api/planning/message');
        assert.equal(posts.at(-1).body.message,'runtime draft');
        await mode('chat');
        await pick('#live-agent-binder-list [data-agent-id="design"]').click();
        assert.match(await summary.innerText(),/Gyroid · Maximize SEA/i);
        assert.equal(await pick('.binder-tab.active[data-agent-id="design"]').isVisible(),true);
        assert.equal(await pick('.binder-tab.status-running[data-agent-id="analysis"]').isVisible(),true);
        await pick('#live-orc-page').waitFor({state:'attached'});
        assert.equal(await pick('#live-chat-page').isVisible(),false);
        gate=true;
        await page.evaluate(()=>refreshLiveRunDetails(liveLastSession));
        await pick('#live-tab-chat').click();
        await reports.click();
        await pick('.binder-attention-tab').click();
        await pick('[data-approval-id="gate-7"][data-decision="approved"]').first().click();
        await page.waitForFunction(()=>document.getElementById('live-orc-alert').hidden);
        assert.equal(posts.at(-1).p,'/api/runs/run/approvals/gate-7/resolve');
        assert.equal(posts.at(-1).body.decision,'approved');
        await pick('#live-tab-chat').click();
        await mode('chat');
        await chat.fill('unfinished question');
        await pick('#conversation-memory').click();
        const toggle=pick('#chat-memory-switch');
        assert.equal(await toggle.isChecked(),false);
        await toggle.check();
        await pick('#conversation-memory[data-enabled=true]').waitFor();
        await shot('memory');
        // Hit-test the emergency control without clicking it.
        assert.ok(await pick('#btn-live-safe-stop').evaluate(node=>{
          const r=node.getBoundingClientRect();
          return node.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }), 'Chat memory must not intercept the emergency control');
        await pick('#chat-memory-text').fill('Use SI units');
        page.once('dialog',d=>d.accept());
        const saved=page.waitForResponse(res=>res.url().endsWith('/chat/memory')&&res.request().postDataJSON().action==='save');
        await pick('#chat-memory-form button').click();
        await saved;
        await page.waitForFunction(()=>document.getElementById('chat-memory-text').value==='');
        await pick('#chat-memory-close').click();
        assert.equal(await chat.inputValue(),'unfinished question');
        await chat.fill('slow chat');
        await chat.press('Enter');
        await page.waitForFunction(()=>document.getElementById('conversation-text').readOnly);
        await mode('system');
        assert.equal(await chat.isEditable(),true);
        await chat.fill('explain live_boot.js');
        const systemReply=page.waitForResponse(res=>res.url().endsWith('/planning/chat')&&res.request().postDataJSON().mode==='system');
        await chat.press('Enter');
        await systemReply;
        assert.equal(posts.at(-1).body.mode,'system');
        assert.equal(posts.at(-1).body.memory_revision,undefined);
        assert.equal(posts.at(-2).body.memory_revision,'b'.repeat(32));
        releaseChat();
        await mode('chat');
        await pick('#conversation-chat-log').getByText('slow answer').waitFor();
        await pick('#conversation-chat-file').setInputFiles({name:'note.txt',mimeType:'text/plain',buffer:Buffer.from('hello')});
        await chat.fill('read this only');
        const fileReply=page.waitForResponse(res=>res.url().endsWith('/planning/chat'));
        await chat.press('Enter');
        await fileReply;
        assert.equal(posts.at(-1).body.memory_revision,undefined);
        assert.deepEqual(posts.at(-1).body.history,[]);
        await pick('#conversation-memory').click();
        await toggle.uncheck();
        await pick('#conversation-memory[data-enabled=false]').waitFor();
        await pick('#chat-memory-close').click();
        assert.equal(await pick('#conversation-chat-log').getByText('slow answer').count(),0);
        const toOrc = () => page.getByRole('button',{name:'Plan with ORC'}).last();
        session.is_running=false;
        Object.assign(session.state,{stage:'idle',setup:{revision:3,blocks:[]}});
        await page.evaluate(()=>refreshPlanningState({force:true}));
        const goal=pick('#orc-brief [name=goal]');
        const askCard = async text => {await chat.fill(text);await chat.press('Enter');};
        await askCard('SEA units');
        await goal.waitFor();
        const mathBox=log.locator('.conversation-reply').last();
        assert.equal(await mathBox.locator('math').count(),8,'Seven inline equations plus one display');
        const inline=mathBox.locator('.live-equation:not(.block)').filter({has:page.locator('mfrac')});
        assert.equal(await inline.count(),1);
        assert.ok(await inline.evaluate(n=>{
          const after=document.createRange();
          after.setStart(n.nextSibling,0);
          after.setEnd(n.nextSibling,1);
          const a=after.getBoundingClientRect(), b=n.getBoundingClientRect();
          return n.nextSibling.textContent.startsWith('로 계산') && a.top<b.bottom && a.bottom>b.top &&
            n.scrollWidth<=n.clientWidth+1 && getComputedStyle(n).display==='inline-block';
        }),'A short fraction should sit in the sentence next to its particle');
        assert.equal(await mathBox.locator('math[display=block] mfrac').count(),1);
        assert.equal(await mathBox.locator('annotation:visible').count(),0,'No duplicate TeX source below equations');
        assert.ok(!(await mathBox.innerText()).includes('\\frac'));
        assert.ok(await mathBox.locator('math msub').count()>0);
        assert.ok(await mathBox.locator('math mfrac').evaluateAll(nodes=>nodes.every(n=>/math/i.test(getComputedStyle(n).fontFamily))),
          'The global UI font must not override the math font');
        assert.equal(await goal.inputValue(),'Compare $m$');
        assert.equal(await pick('#orc-brief [data-plan-steps] math mfrac').count(),1);
        await context.grantPermissions(['clipboard-read','clipboard-write']);
        await mathBox.getByRole('button',{name:'Copy'}).click();
        assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),mathReply);
        await shot('latex');
        await askCard('Math edge cases');
        await mathBox.getByText('Use `$x$`',{exact:false}).waitFor();
        assert.ok(posts.at(-1).body.history.at(-1).answer.startsWith(mathReply));
        const sources=await mathBox.locator('math annotation').allTextContents();
        assert.deepEqual(sources.slice(0,2),['x','2x'],'Keep prices and code separate from adjacent formulas');
        assert.equal(sources.length,3);
        assert.equal(await mathBox.locator('a, img, script').count(),0);
        const preserved=await mathBox.locator('.conversation-content').textContent();
        for(const literal of ['`$x$`','$10 and $20','<img src=x>','$not_math$','$\\frac{1}$','\\$5','\\href'])
          assert.ok(preserved.includes(literal),literal);
        assert.ok(await mathBox.locator('.live-equation.block').evaluate(n=>n.scrollWidth>n.clientWidth && getComputedStyle(n).overflowX==='auto'));
        assert.ok(await mathBox.evaluate(n=>n.scrollWidth<=n.clientWidth+1),'Equation overflowed chat');
        const beforeCards=posts.length;
        await askCard('missing');
        const question=pick('[data-chat-clarify]');
        await question.locator('textarea').fill('25 °C');
        await question.locator('button').click();
        assert.match(await chat.inputValue(),/25 °C/);
        assert.equal(posts.length,beforeCards+1);
        await askCard('Lunch at 12. Compare papers at 25 °C.');
        await page.waitForFunction(()=>document.querySelector('#orc-brief [name=goal]').value==='Compare');
        assert.equal(await goal.inputValue(),'Compare');
        assert.equal(await pick('#orc-brief [name=conditions]').inputValue(),'25 °C');
        await askCard('What should I eat for lunch?');
        await pick('#conversation-chat-log .conversation-reply').last().getByText('Copy').waitFor();
        await page.waitForFunction(()=>!document.querySelector('#conversation-text').readOnly);
        assert.equal(await goal.inputValue(),'Compare');
        await askCard('plan');
        const steps=pick('#orc-brief [data-plan-steps]');
        await steps.waitFor();
        assert.match(posts.at(-1).body.history.at(-2).answer,/25 °C/);
        assert.doesNotMatch(posts.at(-1).body.history.at(-2).answer,/Lunch/);
        assert.deepEqual(await steps.locator('li').allTextContents(),['Measure','<em>Compare</em>']);
        assert.equal(await steps.locator('em').count(),0);
        await shot('chat-plan');
        await goal.fill('Keep my edits');
        await askCard('brief');
        await pick('[data-show-suggestion]').last().waitFor();
        assert.equal(await goal.inputValue(),'Keep my edits');
        assert.equal(posts.length,beforeCards+5,'Cards never submit to ORC');
        assert.ok(!JSON.stringify(posts.at(-1).body.history).includes('Keep my edits'));
        if(width===1920){
          await page.waitForFunction(()=>!['Saving…','Not saved'].includes(document.querySelector('#thread-state').textContent));
          await page.reload();
          await pick('#conversation-history:not([disabled])').waitFor();
          await pick('[data-show-suggestion]').last().waitFor({timeout:2500});
          assert.equal(await goal.inputValue(),'Keep my edits');
          await pick('#conversation-brief').click();
        }
        await askCard('Compare our run with publications');
        await pick('[data-search-terms]').fill('public cell mechanics');
        await pick('[data-search-action]').click();
        await pick('[data-add-source]').waitFor();
        assert.deepEqual(posts.at(-1).body.lookup,{kind:'papers',query:'public cell mechanics'});
        assert.equal(posts.at(-1).body.history,undefined);
        assert.equal(await pick('.chat-source script').count(),0);
        await shot('research');
        await pick('[data-add-source]').click();
        assert.match(await pick('#orc-brief [name=references]').inputValue(),/10.1000\/abc/);
        assert.equal(await goal.inputValue(),'Keep my edits');
        await mode('system');
        await chat.fill('Unsent');
        await mode('chat');
        await askCard('Change settings');
        const transfer=pick('[data-transfer=system]');
        await transfer.waitFor();
        let countBefore=posts.length;
        await transfer.click();
        await mode('system');
        assert.equal(await chat.inputValue(),'Unsent');
        await chat.fill('');
        await mode('chat');
        await transfer.click();
        assert.equal(await chat.inputValue(),'Change settings');
        assert.equal(posts.length,countBefore);
        await mode('orc');
        await orc.fill('');
        await choose('live-chat-target','design');
        await choose('live-chat-mode','approval');
        await mode('chat');
        await askCard('실험 실행해');
        await pick('[data-transfer=orc]').waitFor();
        countBefore=posts.length;
        await mode('orc');
        await orc.fill('Not yet sent');
        await mode('chat');
        await pick('[data-transfer=orc]').click();
        assert.equal(await orc.inputValue(),'Not yet sent');
        assert.equal(await pick('#live-chat-mode').inputValue(),'approval');
        await mode('orc');
        await orc.fill('');
        await choose('live-chat-mode','ask');
        await pick('#live-chat-file').setInputFiles({name:'held.txt',mimeType:'text/plain',buffer:Buffer.from('hello')});
        await pick('#live-chat-file-chip').waitFor();
        await mode('chat');
        await pick('[data-transfer=orc]').click();
        assert.equal(await orc.inputValue(),'');
        await mode('orc');
        await pick('#live-chat-file-remove').click();
        await choose('live-chat-mode','approval');
        await mode('chat');
        await pick('[data-transfer=orc]').click();
        assert.equal(await orc.inputValue(),'실험 실행해');
        assert.equal(await pick('#live-chat-target').inputValue(),'orchestrator');
        assert.equal(await pick('#live-chat-mode').inputValue(),'ask');
        assert.equal(posts.length,countBefore);
        await orc.fill('');
        await mode('chat');
        await pick('#conversation-source').selectOption('papers');
        await askCard('gyroid');
        await page.waitForFunction(()=>!document.querySelector('#conversation-text').readOnly);
        assert.deepEqual(posts.at(-1).body.lookup,{kind:'papers',query:'gyroid'});
        assert.equal(await pick('#conversation-source').inputValue(),'');
        await page.evaluate(s=>LiveConversation.sync({...s,attachment_options:{
          ...s.attachment_options,route_revision:'e'.repeat(64)}}), session);
        await page.evaluate(()=>refreshPlanningState({force:true}));
        await pick('#conversation-brief').click();
        await goal.fill('Private draft');
        await page.evaluate(()=>refreshPlanningState({force:true}));
        assert.equal(await goal.inputValue(),'Private draft');
        await page.evaluate(s=>LiveConversation.sync({...s,attachment_options:{
          ...s.attachment_options,route_revision:'c'.repeat(64)}}), session);
        assert.equal(await goal.isVisible(),false,'Changing provider must close the private draft');
        await pick('#conversation-brief').click();
        assert.equal(await goal.inputValue(),'');
        await page.evaluate(()=>refreshPlanningState({force:true}));
        await chat.fill('Compare peak force');
        await chat.press('Enter');
        await toOrc().click();
        const form = pick('#orc-brief');
        assert.equal(await form.locator('[name=goal]').inputValue(),'Compare peak force');
        const card=pick('#orc-workspace'), heading=card.locator(':scope > summary');
        assert.ok(await pick('#conversation-chat-log #orc-brief').isVisible());
        assert.ok(await card.evaluate(c=>c.previousElementSibling?.classList.contains('conversation-reply')),
          'A message handoff belongs after its reply, not above the conversation');
        await form.locator('[name=conditions]').fill('keep across tabs');
        await heading.click();
        assert.equal(await form.isVisible(),false);
        await mode('orc');
        await pick('#conversation-brief').click();
        assert.ok(await pick('#conversation-runtime #orc-brief').isVisible());
        if (width >= 1280) assert.ok(await card.evaluate(c=>c.scrollHeight <= c.clientHeight+1),
          'Brief footer must fit on desktop');
        await shot('brief-orc');
        const routeCard = pick('#planning-chat-log #orc-inline-route');
        assert.ok(await pick('#planning-chat-log #orc-brief').isVisible(),'Brief belongs inside the ORC conversation');
        const runtimeMap = routeCard.locator('.langgraph-shell.runtime-readonly-map');
        assert.equal(await runtimeMap.isVisible(),false,'Do not pass off a preloaded template as the new plan');
        await routeCard.getByRole('button',{name:'Show registered map'}).click();
        assert.ok(await runtimeMap.isVisible());
        assert.equal(await runtimeMap.locator('.runtime-map-node').count(),runtimeGraph.nodes.length,
          'ORC offers the bound runtime graph without requiring a file or a generated draft');
        const localFile = graph => form.locator('[data-graph-file]').setInputFiles({
          name:'plan.json', mimeType:'application/json', buffer:Buffer.from(JSON.stringify(graph))
        });
        const beforePreview = posts.length;
        await localFile({...previewGraph,execution_enabled:true});
        await form.locator('[role=status]').getByText(/read-only/).waitFor();
        assert.equal(await routeCard.locator('[data-proposed-edge]').count(),0);
        await localFile(previewGraph);
        await routeCard.getByText(/Local preview/).waitFor();
        const action = name=>routeCard.getByRole('button',{name,exact:true});
        const visibleNodes = runtimeMap.locator('.runtime-map-node:visible');
        const visibleWires = runtimeMap.locator('path.runtime-map-edge:visible,path[data-proposed-edge]:visible');
        assert.ok(await action('Pause build').isVisible(),'Show map construction, not a tour of an already completed graph');
        await action('Pause build').click();
        assert.equal(await visibleNodes.count(),1);
        assert.equal(await visibleWires.count(),0);
        await action('Next edit').click();
        assert.equal(await visibleNodes.count(),2);
        await action('Previous edit').click();
        assert.equal(await visibleNodes.count(),1);
        await action('Show full map').click();
        assert.equal(await runtimeMap.locator('.runtime-map-node').count(),runtimeGraph.nodes.length,
          'The ORC plan must use every node of the bound LangGraph, not a separate preview topology');
        assert.equal(await runtimeMap.locator('.runtime-map-edge').count(),runtimeLinks.length);
        assert.equal(await runtimeMap.locator('.erp-map-node').count(),0);
        assert.equal(await runtimeMap.locator('[data-graph-node-id="device_bridge_plane"]').count(),1);
        assert.equal(await runtimeMap.locator('.runtime-map-edge.edge-type-device-bridge').count(),
          runtimeLinks.filter(e=>e.metadata.runtime_edge==='device_bridge').length);
        assert.ok(await routeCard.locator('[data-proposed-edge]').count()>0,'Unregistered links must be distinct');
        await shot('orc-map-local');
        const fitted = await runtimeMap.getAttribute('data-live-graph-scale');
        await routeCard.getByRole('button',{name:'Zoom in',exact:true}).click();
        assert.ok(Number(await runtimeMap.getAttribute('data-live-graph-scale')) > Number(fitted));
        await routeCard.getByRole('button',{name:'Fit map',exact:true}).click();
        assert.equal(await runtimeMap.getAttribute('data-live-graph-scale'),fitted);
        await routeCard.getByRole('button',{name:'Close preview'}).click();
        assert.equal(await routeCard.locator('[data-proposed-edge]').count(),0);
        assert.equal(await runtimeMap.locator('.runtime-map-node').count(),runtimeGraph.nodes.length);
        // A compiled graph includes fixed roles that never had their own add_node edits.
        const recorded = {...previewGraph, title:'압축 시험',nodes:previewGraph.nodes.map(({id})=>({
          id,role:['equipment','analysis'].includes(id)?'capability':id==='idle'?'entry':id==='complete'?'success':'failure',
          purpose:id==='equipment'?'측정':id==='analysis'?'해석':undefined
        }))};
        const program = {title:recorded.title, actions:[
          {op:'add_node',stage:'equipment',purpose:'측정'}, {op:'add_node',stage:'analysis',purpose:'해석'},
          ...recorded.edges.map(e=>({...e,op:'connect'}))
        ]};
        recorded.program_digest = execFileSync(process.env.AX4LAB_PYTHON || 'python3',
          ['-c','import json,sys; from orchestrator.approval_binding import fingerprint; print(fingerprint(json.load(sys.stdin)))'],
          {input:JSON.stringify(program),encoding:'utf8'}).trim();
        await localFile(recorded);
        await routeCard.getByText(/Local preview/).waitFor();
        assert.ok(await routeCard.getByText(/Edit sequence/).isVisible());
        await action('Pause build').click();
        await action('Next edit').click();
        await action('Next edit').click();
        assert.ok(await routeCard.getByText('Build · 3 / 6').isVisible());
        assert.equal(await visibleWires.count(),1);
        await action('Close preview').click();
        await localFile({...recorded, title:'Changed'});
        await routeCard.getByText(/Reconstructed build/).waitFor();
        await action('Close preview').click();
        assert.equal(posts.length,beforePreview);
        assert.equal(await form.locator('[name=conditions]').inputValue(),'keep across tabs');
        await mode('system');
        assert.equal(await card.isVisible(),false);
        await reports.click();
        await pick('#setup-brief').click();
        assert.equal(await form.locator('[name=conditions]').inputValue(),'keep across tabs');
        await mode('chat');
        await heading.click();
        assert.equal(posts.at(-1).p,'/api/planning/chat');
        await toOrc().click();
        await form.locator('[name=conditions]').fill('30 mm');
        await form.locator('[name=goal]').fill('Compare peak force\nConditions: dry');
        const saveBrief = page.waitForEvent('download');
        page.once('dialog',d=>d.accept());
        await form.getByText('Save brief').click();
        await form.locator('[name=conditions]').fill('other');
        await form.locator('[data-file]').setInputFiles(await (await saveBrief).path());
        await form.getByText('Loaded text only.',{exact:false}).waitFor();
        assert.equal(await form.locator('[name=conditions]').inputValue(),'30 mm');
        await form.locator('[name=goal]').scrollIntoViewIfNeeded();
        await shot('planning-brief');
        session.state.setup.revision=4;
        await page.evaluate(()=>refreshPlanningState({force:true}));
        await form.locator('[type=submit]').click();
        assert.equal(posts.filter(x=>x.p.endsWith('/brief')).length,0);
        assert.equal(await form.locator('[name=conditions]').inputValue(),'30 mm');
        session.state.setup.revision=3;
        await page.evaluate(()=>refreshPlanningState({force:true}));
        await form.locator('[type=submit]').click();
        const create = form.getByRole('button',{name:'Create draft'});
        await create.click();
        await form.getByText('Try review again').waitFor();
        await page.evaluate(()=>refreshPlanningState({force:true}));
        assert.ok(await routeCard.getByText(/Unconfirmed · Preview only/).isVisible());
        assert.ok(await action('Show full map').isVisible());
        assert.equal(await pick('#orc-review').isVisible(),false);
        assert.equal(await form.locator('[name=conditions]').inputValue(),'30 mm');
        await create.evaluate(b=>{b.click();b.click()});
        const check = pick('#orc-review').getByRole('button',{name:'Recheck',exact:true});
        await check.waitFor();
        assert.ok(await pick('#conversation-runtime #orc-review').isVisible(),
          'Create draft from Chat follows the build into ORC without another tab click');
        await mode('chat');
        assert.ok(await pick('#conversation-chat-log #orc-review').isVisible());
        await mode('orc');
        assert.ok(await pick('#conversation-runtime #orc-review').isVisible());
        assert.ok(await routeCard.isVisible(),'A compiled ORC draft opens in the transcript, not just the Graph tab');
        await action('Show full map').click();
        const detail = routeCard.locator('.erp-stage-detail');
        assert.match(await detail.innerText(), /Start the test/);
        await routeCard.getByRole('button',{name:'Next connection'}).click();
        assert.match(await detail.innerText(), /Transfer the measured curve/);
        assert.equal(await runtimeMap.locator('.runtime-map-edge.edge-active').count(),1);
        assert.equal(await runtimeMap.locator('[data-graph-node-id="analysis"].is-target').count(),1);
        // A changed setup invalidates approval but not the position in the same proposal.
        await page.evaluate(s=>ORCReview.render({...s,route_design_stale:true}),
          {...session.state,planning_session_id:session.planning_session_id});
        assert.match(await detail.innerText(), /Transfer the measured curve/);
        await page.evaluate(()=>refreshPlanningState({force:true}));
        await page.evaluate(()=>renderPlanningMessageDom([]));
        assert.match(await detail.innerText(), /Transfer the measured curve/);
        assert.ok(await detail.evaluate(el=>{
          const r=el.getBoundingClientRect(), log=el.closest('[role=log]').getBoundingClientRect();
          return r.top>=log.top && r.bottom<=log.bottom && el.scrollWidth<=el.clientWidth+1;
        }),'Current handoff must be visible without scrolling past the map');
        await shot('orc-langgraph');
        await runtimeMap.locator('[data-graph-node-id="equipment"]').click();
        assert.ok(await routeCard.isVisible(),'A node inspection must not take the user out of ORC');
        assert.match(await detail.innerText(), /Missing measurement/);
        assert.match(await detail.innerText(), /Transfer the measured curve/);
        await routeCard.getByRole('button',{name:'Play route'}).click();
        await routeCard.getByRole('button',{name:'Pause route'}).click();
        const currentRoute = {...session.state,planning_session_id:session.planning_session_id};
        await page.evaluate(s=>ORCReview.render({...s,route_design_activity:'authoring_graph'}),currentRoute);
        assert.equal(await routeCard.locator('[data-proposed-edge]').count(),0);
        assert.equal(await visibleNodes.count(),0,'Do not display the registered route as new work while waiting');
        assert.ok(await pick('#planning-chat-log .erp-build-steps [data-state=active]').isVisible());
        const updateBuild = (session_id,len=4,status='checking_transitions')=>page.evaluate(([session_id,len,status])=>window.testStream.dispatchEvent(
          new MessageEvent('update',{data:JSON.stringify({event_type:'route_design_progress',run_id:'run',
            payload:{session_id,status,build:[
              {op:'add_node',stage:'analysis'}, {op:'add_node',stage:'equipment'},
              {op:'connect',source:'equipment',target:'analysis'},
              {op:'connect',source:'analysis',target:'complete'}
            ].slice(0,len)}})})),[session_id,len,status]);
        await updateBuild('foreign');
        assert.equal(await visibleNodes.count(),0);
        await updateBuild('example-session',1,'streaming_graph');
        assert.deepEqual(await visibleNodes.evaluateAll(ns=>ns.map(n=>n.dataset.graphNodeId)),['analysis']);
        await updateBuild('example-session',2,'streaming_graph');
        assert.equal(await visibleNodes.count(),2);
        assert.equal(await action('Pause build').count(),0);
        assert.equal(await visibleWires.count(),0);
        await updateBuild('example-session',3,'streaming_graph');
        assert.ok(await routeCard.getByText(/Streaming/).isVisible());
        assert.equal(await visibleWires.count(),1);
        assert.equal(await visibleWires.getAttribute('data-from'),'equipment');
        const center = await visibleNodes.evaluateAll(ns=>{
          const r = ns[0].closest('.langgraph-shell').getBoundingClientRect();
          const boxes = ns.map(n=>n.getBoundingClientRect());
          return (Math.min(...boxes.map(b=>b.left)) + Math.max(...boxes.map(b=>b.right)))/2 - r.left - r.width/2;
        });
        assert.ok(Math.abs(center) < 25,'Center the partially constructed map in its viewport');
        await page.waitForFunction(()=> {
          const log=document.querySelector('#planning-chat-log'), map=log.querySelector('.langgraph-shell');
          const a=log.getBoundingClientRect(), b=map?.getBoundingClientRect();
          return b && b.top>=a.top-1 && b.bottom<=a.bottom+1;
        },null,{timeout:1700});
        await shot('orc-building');
        await updateBuild('example-session',4,'repairing_contract');
        assert.match(await pick('.orc-route-progress').innerText(),/Repairing route contracts/);
        assert.ok(await routeCard.getByText('Repairing · Draft only').isVisible());
        const drawnLinks = () => runtimeMap.locator('path[data-from][data-to]').evaluateAll(lines =>
          lines.filter(p=>getComputedStyle(p).display!=='none' && p.getTotalLength()>0).length);
        assert.equal(await drawnLinks(),2);
        await shot('orc-repair');
        await updateBuild('example-session');
        // A horizontal SVG path can have a zero-height bounding box even when stroked.
        assert.equal(await drawnLinks(),2);
        assert.equal(await action('Pause build').count(),0);
        for (const [outcome, message] of [['applied', 'Route repair verified'], ['held', 'Previous draft retained']]) {
          await page.evaluate(([s,outcome])=>{
            const draft = s.pending_request.request.draft;
            draft.inverse_design = {...draft.inverse_design, structured_review: {contract_repair:{outcome}}};
            draft.digest = (outcome === 'applied' ? '3' : '4').repeat(64);
            ORCReview.render(s);
          },[currentRoute,outcome]);
          assert.ok((await pick('#orc-review').innerText()).includes(message));
        }
        await page.evaluate(s=>ORCReview.render(s),currentRoute);
        assert.ok(await routeCard.isVisible());
        await mode('chat');
        assert.equal(await pick('#orc-review').count(),1);
        const sent = posts.filter(x=>x.p.endsWith('/brief'));
        assert.equal(sent.length,2);
        assert.deepEqual(Object.keys(sent[1].body).sort(),['conditions','confirmed','goal','references','route_revision','run_id','session_id','setup_revision','unknowns']);
        await check.click();
        await pick('#orc-review').getByText('Installed graph differs',{exact:false}).waitFor();
        const canvasLink=pick('#orc-review a[href^="/ide/live-canvas"]');
        assert.equal(await canvasLink.getAttribute('href'),'/ide/live-canvas#review='+'1'.repeat(64));
        assert.equal(await canvasLink.getAttribute('target'),'_blank');
        assert.equal(await pick('#orc-review a[href="/ide?stage=analysis"]').count(),1);
        assert.ok(await pick('#orc-review').getByText('Check setup').isVisible());
        assert.ok(await canvasLink.evaluate(node=>{
          const r=node.getBoundingClientRect();
          return node.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }),'Canvas must be reachable after Recheck');
        await shot('planning-review');
        const reportBtn = pick('#orc-review').getByText('Export review');
        const savedReport = page.waitForEvent('download');
        await reportBtn.click();
        const jsonPath = await (await savedReport).path();
        const savedData = JSON.parse(fs.readFileSync(jsonPath,'utf8'));
        assert.equal(savedData.execution_enabled,false);
        assert.ok(!JSON.stringify(savedData).includes('Compare peak force'));
        await pick('#orc-review').getByText('Keep alternative').click();
        await pick('#orc-review [aria-label="Alternative name"]').fill('Original');
        await pick('#orc-review').getByText('New alternative').click();
        const reusedGoal = await form.locator('[name=goal]').inputValue();
        if(width===1920){
          await form.locator('[name=conditions]').fill('dry at 20 C');
          await page.waitForFunction(()=>!['Saving…','Not saved'].includes(document.querySelector('#thread-state').textContent));
          await page.reload();
          await pick('#conversation-history:not([disabled])').waitFor();
          await pick('#conversation-brief').click();
          await pick('#orc-review').getByText('Use saved brief').click({timeout:2500});
          assert.equal(await form.locator('[name=conditions]').inputValue(),'dry at 20 C');
          assert.equal(posts.filter(x=>x.p.endsWith('/brief')).length,2);
        }
        await create.click();
        await pick('#orc-review').getByText('Revision 2',{exact:false}).waitFor();
        await check.click();
        await pick('#orc-review').getByText('Keep alternative').click();
        const rpt=page.waitForEvent('download');
        await pick('#orc-review').getByText('Export RPT').click();
        const reportText=fs.readFileSync(await (await rpt).path(),'utf8');
        assert.match(reportText,width===1920?/descriptive comparison only/:/Matched/);
        assert.match(reportText,/250/);
        assert.match(reportText,/Original/);
        assert.doesNotMatch(reportText,/Compare peak force/);
        await shot('planning-compare');
        await card.getByRole('button',{name:'Open graph'}).click();
        assert.ok(await pick('#live-route-planning #orc-review').isVisible());
        assert.equal(await pick('#orc-review [aria-label="Alternative name"]').first().inputValue(),'Original');
        session.state.route_design_stale = true;
        await page.evaluate(()=>refreshPlanningState({force:true}));
        assert.equal(await reportBtn.isVisible(),false);
        await check.click();
        await pick('#orc-review').getByText('Keep alternative').click();
        const reviewPanel = await pick('#orc-review').textContent();
        assert.deepEqual([reusedGoal,reviewPanel.includes('descriptive comparison only'),reviewPanel.includes('[6,8] → [5,10]')],
          ['Compare peak force\nConditions: dry',true,true]);
        await page.waitForFunction(()=>document.querySelector('#thread-state').textContent==='Saved' ||
          document.querySelector('#thread-state').textContent==='Some turns temporary');
        await page.reload();
        await pick('#live-boot-cover').waitFor({state:'hidden'});
        await reports.click();
        await page.evaluate(()=>setLiveView('graph'));
        await pick('#orc-review .orc-controls').getByText('Revision 2',{exact:false}).waitFor();
        assert.equal(await reportBtn.isVisible(),false);
        await pick('#orc-review').getByText('Restored · Revision 1',{exact:true}).waitFor({timeout:5000});
        await pick('#orc-review tr').filter({hasText:'Restored · Revision 1'}).getByText('Remove').click();
        await pick('#orc-review [data-review-file]').setInputFiles(jsonPath);
        await pick('#orc-review').getByText('Imported · Revision 1').waitFor();
        assert.equal(await reportBtn.isVisible(),false);
        await pick('#live-tab-chat').click();
        await mode('orc');
        const previousCount=posts.length;
        await page.evaluate(s=>window.LiveConversation.sync({...s,chat_options:{available:false}}),session);
        await orc.fill("don't retarget");
        await page.evaluate(()=>sendPlanningMessage("don't retarget",true));
        assert.equal(posts.length,previousCount);
        assert.equal(await orc.inputValue(),"don't retarget");
        assert.equal(await page.evaluate(()=>collectPlanningPayload("stop").message),"stop");
        assert.deepEqual(await page.evaluate(()=>{
          const stream = window.testStream;
          const hide = hidden=>{
            Object.defineProperty(document,'hidden',{configurable:true,value:hidden});
            document.dispatchEvent(new Event('visibilitychange'));
          };
          liveLastSession.is_running=true;
          hide(true);
          const keptRunning=!stream.closed;
          hide(false);
          liveLastSession.is_running=false;
          liveLastSession.state.stage='idle';
          hide(true);
          const released=!!stream.closed;
          hide(false);
          const current=window.testStream;
          hide(false);
          return [keptRunning,released,current!==stream,window.testStream===current];
        }),[true,true,true,true],'Only hidden idle tabs should release their event connection and reconnect once');
        assert.deepEqual(errors,[]);
        console.log('PASS Live conversation',width);
      } catch(e) {
        await shot('failed');
        console.error({width,errors,posts:posts.map(item=>item.p)});
        throw e;
      } finally {await context.close();store.close();}
    }
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
