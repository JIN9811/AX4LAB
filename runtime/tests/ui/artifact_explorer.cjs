// Render the shipped Live page with local synthetic files, never the device server.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {execFileSync}=require('node:child_process');
const {chromium}=require('playwright-core');
const html=execFileSync(process.env.AX4LAB_PYTHON||'python3',['-c',
  'import jinja2;print(jinja2.Environment(loader=jinja2.FileSystemLoader("web/templates")).get_template("planning.html").render(title="Live GUI",replay=False))'
],{encoding:'utf8'});
const files=[];
for(let loop=0;loop<15;loop++){
  for(const name of ['stress_strain.csv','force_displacement.csv','compression_summary.json','energy_absorption.png','analysis_report.pdf','manifest.json','events.jsonl']){
    const p=`runtime/loops/loop-${String(loop+1).padStart(6,'0')}/analysis_agent/attempt-000001/derived/${name}`;
    const url='/api/runs/demo/artifact-file/'+p;
    files.push({name,path:p,url,download_url:url+'?download=1',run_id:'demo',agent:'analysis_agent',
      loop_index:loop,attempt_index:1,suffix:path.extname(name),specimen_id:'Gyroid-'+String(loop+1).padStart(2,'0'),
      source_kind:'derived',modified_at:Date.UTC(2026,11,12,3,2*loop)/1000,
      preview_kind:name.endsWith('.png')?'image':'text',size_bytes:24380,archive_status:'complete'});
  }
}
files.push({run_id:'demo',name:'old.stl',path:'old.stl'});
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE,args:['--disable-gpu']});
  try{
    const page=await browser.newPage({viewport:{width:1920,height:1080},reducedMotion:'reduce',serviceWorkers:'block'});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('console',msg=>{if(['warning','error'].includes(msg.type()))console.log(msg.type(),msg.text().slice(0,200));});
    page.setDefaultTimeout(4500);
    const agents=['orchestrator','design','specimen','vision','manipulation','equipment','analysis','knowledge','bo','guardian'];
    const session={planning_session_id:'fixture',state:{mode:'test',run_id:'demo',loop_count:15,stage:'analysis',
      active_goal:'Gyroid compression study',run_metadata:{planning_cycle_contract:{total_cycles:15}}},messages:[]};
    await page.addInitScript(()=>{window.EventSource=class{addEventListener(){} close(){}};});
    await page.route('**/*',route=>{
      const url=new URL(route.request().url()),p=url.pathname;
      if(url.origin!=='http://127.0.0.1')return route.abort();
      if(p==='/live')return route.fulfill({contentType:'text/html',body:html});
      if(p.startsWith('/static/')){
        const file=path.resolve('web','.'+p);
        if(file.startsWith(path.resolve('web/static')+path.sep)&&fs.existsSync(file))return route.fulfill({path:file});
      }
      if(p==='/api/planning/session')return route.fulfill({json:session});
      if(p==='/api/planning/bootstrap')return route.fulfill({json:{ok:true,session}});
      if(p==='/api/runtime/agent-manifests')return route.fulfill({json:{agents:agents.map(id=>({id}))}});
      if(p==='/api/runs/demo/artifacts')return route.fulfill({json:{run_id:'demo',artifacts:files}});
      if(p.endsWith('stress_strain.csv')){
        const extra=files.find(f=>f.url===p)?.size_bytes===1024?'\n1.25,60.34':'';
        return route.fulfill({body:'Strain (%),Stress (MPa)\n0.00,0.00\n0.25,13.50\n0.50,28.46\n0.75,36.01\n1.00,54.12'+extra});
      }
      return route.fulfill({json:{ok:true,events:[],pending:[]}});
    });
    await page.goto('http://127.0.0.1/live');
    assert.equal(page.url(),'http://127.0.0.1/live');
    assert.equal(await page.title(),'Live GUI');
    const el=s=>page.locator(s);
    await el('#live-boot-cover').waitFor({state:'hidden'});
    await el('#live-agent-binder-list [data-agent-id="analysis"]').click();
    await el('[data-live-view="artifacts"]').click();
    await el('[data-ae-file]').first().waitFor();
    const shot=async name=>{if(process.argv[2])await page.screenshot({path:path.join(process.argv[2],name+'.png')});};
    await page.mouse.move(0,0);
    await shot('outputs');
    assert.match(await el('[data-ae-file]').first().innerText(),/Derived/);
    assert.equal(await el('[data-ae-file]').count(),80);
    await el('[data-ae-group="data"]').click();
    assert.equal(await el('[data-ae-file]').count(),45);
    await el('[data-ae-search]').fill('Gyroid-15 stress');
    await el('[data-ae-file]').click();
    await page.getByText('13.50',{exact:true}).waitFor();
    const [download]=await Promise.all([page.waitForEvent('download'),el('[data-ae-action="export"]').click()]);
    const index=JSON.parse(fs.readFileSync(await download.path(),'utf8'));
    assert.equal(index.files.length,1);
    assert.equal(index.files[0].cycle,15);
    assert.equal(index.files[0].output_group,'data');
    await el('[data-ae-search]').fill('stress');
    await shot('preview');
    // A stream update can replace a file without changing the inventory length.
    const latest=files.find(f=>f.loop_index===14 && f.name==='stress_strain.csv');
    latest.size_bytes=1024;
    await page.evaluate(session=>refreshLiveRunDetails(session),session);
    await page.getByText('60.34',{exact:true}).waitFor();
    assert.match(await el('.ae-preview .ae-meta').first().innerText(),/1\.0 KB/);
    assert.equal(await el('[data-ae-search]').inputValue(),'stress');
    await el('[data-ae-file]').first().press('ArrowDown');
    assert.match(await el('.ae-preview').innerText(),/Cycle 14/);
    await page.keyboard.press('Escape');
    assert.ok(await el('.ae-preview').isHidden());
    await el('[data-ae-search]').fill('');
    await el('[data-ae-mode="folders"]').click();
    await el('[data-ae-folder="runtime"]').click();
    await el('[data-ae-folder="runtime/loops"]').click();
    await el('[data-ae-folder="runtime/loops/loop-000002"]').click();
    assert.equal(await el('[data-ae-file]').count(),7);
    await el('[data-ae-action="all"]').first().click();
    assert.equal(await el('[data-ae-group="geometry"] small').innerText(),'1');
    await el('[data-ae-action="current"]').click();
    for(const [width,height] of [[1280,720],[390,844]]){
      await page.setViewportSize({width,height});
      await el('[data-ae-search]').fill('stress');
      await el('[data-ae-file]').first().click();
      await page.getByText('13.50',{exact:true}).waitFor();
      await shot('preview-'+width);
      assert.ok(await el('.artifact-explorer').evaluate(node=>node.scrollWidth<=node.clientWidth+1));
      await el('[data-ae-action="close"]').click();
      await el('[data-ae-file]').first().waitFor();
    }
    const replay=await page.evaluate(()=>{
      const root=document.createElement('div');
      const explorer=new window.AtrArtifactExplorer.Explorer(root);
      explorer.update({run:'demo',readOnlyReplay:true,includeHistory:true,
        files:[{run_id:'demo',path:'old.csv',url:'/api/runs/demo/artifact-file/old.csv'}]});
      root.querySelector('[data-ae-file]').click();
      return [root.querySelectorAll('[data-ae-action="export"],[data-ae-action="refresh"],.ae-preview a').length,
        root.querySelector('.ae-preview-content').textContent];
    });
    assert.equal(replay[0],0);
    assert.match(replay[1],/unavailable/);
    assert.deepEqual(errors,[]);
    console.log('Live: browse, search, filter, preview, index download and navigation passed.');
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
