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
      await page.addInitScript(()=>{window.EventSource=class {constructor(){queueMicrotask(()=>this.onopen?.());} addEventListener(){} close(){}};});
      await context.route('**/*',route=>{
        const req=route.request(),url=new URL(req.url()),p=url.pathname;
        if(url.origin!=='http://127.0.0.1')return route.abort();
        if(p==='/live')return route.fulfill({contentType:'text/html',body:html});
        if(p.startsWith('/static/')){
          const file=path.resolve('web','.'+p);
          if(file.startsWith(path.resolve('web/static')+path.sep)&&fs.existsSync(file))return route.fulfill({path:file});
        }
        if(p==='/api/planning/session')return route.fulfill({json:session});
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
            if(posts.filter(x=>x.p===p).length===1)return route.fulfill({status:409,json:{detail:'Try review again'}});
            const revision=body.alternative_to?2:1;
            session.state.pending_request={purpose:'route_design',pending_id:'id'+revision,request:{draft:{
              kind:'plan',language:'en',summary:'Compare the specimens',revision,stages:[],transitions:[],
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
            if(body.message==='slow chat')return new Promise(resolve=>{
              releaseChat=()=>resolve(route.fulfill({json:{answer:'slow answer'}}));
            });
            if(body.message==='reject')return route.fulfill({status:409,json:{detail:'Retry safely'}});
            return route.fulfill({json:{answer:'A <script>literal</script> reply',...(body.mode==='system'?{
              proposal:{id:'sample',digest:'a'.repeat(64),diff:'- #ffffff\n+ #eeeeee',base:'123',file:'web/static/bo_visualization.js',test:'bo_visualization.test.cjs'}}:{})}});
          }
          return route.fulfill({json:{ok:true,session,applied:true}});
        }
        return route.fulfill({json:{}});
      });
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
        await mode('system');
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
        await shot('orc-open');
        assert.equal(await outline(group),collapsedBorder);
        await group.locator('.planning-agent-chat-hide').click();
        assert.equal(await outline(group),collapsedBorder);
        await outline(pick('#planning-chat-log .planning-chat-operator-direct').first());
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
        await outline(pick('#conversation-system-log .conversation-reply'));
        await shot('system');
        assert.equal(posts.length,3);
        page.once('dialog',d=>d.dismiss());
        await apply.click();
        assert.equal(posts.length,3);
        page.once('dialog',d=>d.accept());
        await apply.click();
        await page.getByText('Applied to main').waitFor();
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
        await chat.fill('Compare peak force');
        await chat.press('Enter');
        await toOrc().click();
        const form = pick('#orc-brief');
        assert.equal(await form.locator('[name=goal]').inputValue(),'Compare peak force');
        await form.getByText('Cancel').click();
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
        await shot('planning-brief');
        const create = form.getByRole('button',{name:'Create draft'});
        await create.click();
        await form.getByText('Try review again').waitFor();
        assert.equal(await form.locator('[name=conditions]').inputValue(),'30 mm');
        await create.evaluate(b=>{b.click();b.click()});
        const check = pick('#orc-review').getByRole('button',{name:'Recheck',exact:true});
        await check.waitFor();
        const sent = posts.filter(x=>x.p.endsWith('/brief'));
        assert.equal(sent.length,2);
        assert.deepEqual(Object.keys(sent[1].body).sort(),['conditions','confirmed','goal','references','route_revision','run_id','session_id','setup_revision','unknowns']);
        await check.click();
        await pick('#orc-review').getByText('Installed graph differs',{exact:false}).waitFor();
        const canvasLink=pick('#orc-review a[href^="/ide/live-canvas"]');
        assert.equal(await canvasLink.getAttribute('href'),'/ide/live-canvas#review='+'1'.repeat(64));
        assert.equal(await canvasLink.getAttribute('target'),'_blank');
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
        await create.click();
        await pick('#orc-review').getByText('Revision 2',{exact:false}).waitFor();
        await check.click();
        await pick('#orc-review').getByText('Keep alternative').click();
        const rpt=page.waitForEvent('download');
        await pick('#orc-review').getByText('Export RPT').click();
        const reportText=fs.readFileSync(await (await rpt).path(),'utf8');
        assert.match(reportText,/Matched/);
        assert.match(reportText,/250/);
        assert.match(reportText,/Original/);
        assert.doesNotMatch(reportText,/Compare peak force/);
        await shot('planning-compare');
        session.state.route_design_stale = true;
        await page.evaluate(()=>refreshPlanningState({force:true}));
        assert.equal(await reportBtn.isVisible(),false);
        await check.click();
        await pick('#orc-review').getByText('Keep alternative').click();
        const reviewPanel = await pick('#orc-review').textContent();
        assert.deepEqual([reusedGoal,reviewPanel.includes('descriptive comparison only'),reviewPanel.includes('[6,8] → [5,10]')],
          ['Compare peak force\nConditions: dry',true,true]);
        await page.reload();
        await pick('#live-boot-cover').waitFor({state:'hidden'});
        await reports.click();
        await page.evaluate(()=>setLiveView('graph'));
        await pick('#orc-review').getByText('Revision 2',{exact:false}).waitFor();
        assert.equal(await reportBtn.isVisible(),false);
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
        assert.deepEqual(errors,[]);
        console.log('PASS Live conversation',width);
      } catch(e) {
        await shot('failed');
        console.error({width,errors,posts:posts.map(item=>item.p)});
        throw e;
      } finally {await context.close();}
    }
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
