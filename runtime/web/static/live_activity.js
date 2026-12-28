// Read-only projections. Request identity comes from the browser journal, run identity from the graph.
(() => {
  'use strict';
  const label = s => String(s || '').replace(/_agent$/, '').replace(/[_.-]/g,' ').replace(/^./, c=>c.toUpperCase());
  const duration = ms => !Number.isFinite(ms) ? '' : ms < 1000 ? ms+' ms' : (ms/1000).toFixed(1)+' s';
  const terminal = s => ['answered','completed','failed','cancelled','interrupted','unconfirmed'].includes(s);
  const role = s => String(s || '').replace(/_agent$/, '');
  const join = (...parts) => parts.filter(Boolean).join(' · ');
  const cycleName = c => c ? 'Cycle '+c : '';
  const names = {chat:'AX4LAB',system:'System',orc:'Orchestrator',recorded:'Orchestrator',operation:'MCP',
    settings_review:'Settings review',settings_apply:'Settings',settings_cancel:'Settings',system_apply:'System',
    device_apply:'Device bindings',setup_action:'Experiment setup',bo:'BO'};

  // Join by native IDs. Concurrent calls by the same owner must remain distinct.
  function stepsFor(row) {
    const data = row.result || {}, receipt = data.receipt_id || row.receipt_id;
    const steps = (row.trace?.steps || []).map(s=>({...s}));
    const index = new Map(steps.filter(s=>s.id).map(s=>[s.id,s]));
    const add = (id, step) => {
      const current = index.get(id);
      if (current) return current;
      steps.push(step);
      if (id) index.set(id, step);
      return step;
    };
    for (const t of Array.isArray(data.tasks) ? data.tasks : []) {
      const step = add(t.task_id,{id:t.task_id, kind:'delegation', name:t.owner, owner:t.owner,
        parent:t.parent_task_id, status:t.status || 'assigned'});
      step.version = t.version;
    }
    for (const c of Array.isArray(data.calls) ? data.calls : []) {
      const step = add(c.call_id,{id:c.call_id, kind:'tool', name:c.tool, owner:c.owner, parent:c.task_id});
      if (c.status) step.status = c.status;
    }
    if (row.target === 'operation') {
      let step = steps.find(s=>s.kind==='tool');
      if (!step) step = add(receipt,{kind:'tool', name:data.operation || row.operation, status:row.status});
      if (data.ok === false) step.status = 'failed';
      step.receipt = receipt;
    }
    const roots = [];
    const assigned = steps.filter(s=>s.kind==='delegation');
    for (const s of steps) {
      let parent = index.get(s.parent);
      // The model gateway reports roles, not native tool IDs. Group only a unique
      // enclosing assignment for display. Never manufacture a parent in the receipt.
      if (s.kind==='model' && s.owner && !s.parent) {
        const matches=assigned.filter(t=>t.owner===s.owner && t.offset_ms<=s.offset_ms &&
          (t.elapsed_ms==null || t.offset_ms+t.elapsed_ms>=s.offset_ms+(s.elapsed_ms||0)));
        if(matches.length===1) parent=matches[0];
      }
      if (parent && parent !== s && ['delegation','session'].includes(parent.kind)) (parent.children ||= []).push(s);
      else roots.push(s);
    }
    return {steps,roots};
  }

  function curve(rows) {
    if (rows.length < 4) return null;
    const keys = rows[0].map(s=>s.trim().toLowerCase());
    const x = keys.findIndex(s=>['disp','displacement'].includes(s));
    const y = keys.findIndex(s=>['load','force'].includes(s));
    const unit = rows[1][y]?.trim().toLowerCase();
    if (rows[1][x]?.trim().toLowerCase()!=='mm' || !['kgf','n','kn'].includes(unit)) return null;
    const factor = unit==='kgf' ? 9.80665 : unit==='kn' ? 1000 : 1;
    const points = [];
    for (let i=2; i<rows.length; i++) {
      if (!rows[i][x]?.trim() || !rows[i][y]?.trim()) continue;
      const a=Number(rows[i][x]), b=Number(rows[i][y])*factor;
      if (Number.isFinite(a) && Number.isFinite(b)) points.push([a,b]);
    }
    return points.length>1 ? points : null;
  }

  if (typeof module!=='undefined') { module.exports={stepsFor, curve}; return; }
  const el = id=>document.getElementById(id);
  const node = (tag,cls,text) => {
    const n=document.createElement(tag);
    if(cls) n.className=cls;
    if(text!=null) n.textContent=text;
    return n;
  };
  function button(text,click,cls='thread-link') {
    const b=node('button',cls,text);
    b.type='button';
    b.onclick=click;
    return b;
  }
  function group(text,cls='activity-fold') {
    const details=node('details',cls);
    details.append(node('summary','',text));
    return details;
  }
  function raw(title,value) {
    const info=group(title);
    // Keep payloads off the main rendering path. Only owner-returned data is supplied.
    info.ontoggle=()=>{
      if (info.open && info.children.length===1)
        info.append(node('pre','',JSON.stringify(value,null,2)));
    };
    return info;
  }
  function actor(owner, text) {
    const key=role(owner), agent=window.liveAgentById?.(key);
    const badge=node('span','activity-actor');
    badge.dataset.role=key;
    const icon = agent?.id===key && agent.iconPath;
    if (icon) {
      const img=node('img'); img.alt=''; img.src=icon; badge.append(img);
    } else {
      badge.innerHTML=window.AX4LABLiveCards.headingIcon(key==='system'?'execution':key==='operation'?'route':'response');
    }
    badge.append(node('strong','',text || names[key] || label(key)));
    return badge;
  }
  function state(value) {
    const tag=node('small','activity-state',label(value));
    tag.dataset.state=value;
    return tag;
  }
  function link(host, text, path, external=false) {
    if(!path) return;
    let url;
    try {url=new URL(path,location.href);} catch {return;}
    const local=url.origin===location.origin && (url.pathname.startsWith('/api/') ||
      (external && String(path).startsWith('/')));
    if (!local && !(external && url.protocol==='https:')) return;
    const a=node('a','activity-source',text+' ↗');
    a.href=url.href; a.target='_blank'; a.rel='noopener noreferrer';
    host.append(a);
  }
  async function read(path) {
    const res=await fetch(path,{cache:'no-store'});
    if(!res.ok) throw Error('Unavailable');
    return res.json();
  }
  function plot(url,limit) {
    const box=group('Load–displacement curve');
    const host=node('div','activity-plot');
    const ranges=node('div','activity-ranges');
    box.append(ranges);
    box.append(host);
    let chart, request, resize;
    const close=()=>{
      request?.abort();
      resize?.disconnect();
      chart?.dispose();
      chart=null;
      ranges.replaceChildren();
      host.replaceChildren();
    };
    box.ontoggle=async()=>{
      close();
      if(!box.open) return;
      request=new AbortController();
      const {signal}=request;
      host.textContent='Reading measurements…';
      try {
        const res=await fetch(url,{signal,redirect:'error'});
        if (!res.ok || Number(res.headers.get('content-length'))>4*1024*1024) throw Error();
        const text=await res.text();
        if(signal.aborted || !box.isConnected) return;
        if(text.length>4*1024*1024) throw Error();
        const points=curve(window.AX4LABArtifactCatalog.csvRows(text,Infinity));
        if(!points) throw Error();
        host.replaceChildren();
        chart=window.echarts.init(host,null,{renderer:'canvas'});
        const axis=(name)=>({type:'value',name,nameLocation:'middle',nameGap:25,
          nameTextStyle:{color:'#a5bbd6',fontSize:11},axisLabel:{color:'#a5bbd6',fontSize:10},
          splitLine:{lineStyle:{color:'#23364c'}}});
        chart.setOption({animation:false,grid:{left:56,right:14,top:14,bottom:45},
          tooltip:{trigger:'axis',renderMode:'richText',confine:true,valueFormatter:v=>Number(v).toFixed(2)+' N'},
          xAxis:axis('Displacement (mm)'),yAxis:{...axis('Load (N)'),nameGap:39},
          series:[{name:'Load',type:'line',showSymbol:false,sampling:'lttb',color:'#62d9ec',data:points}]});
        if(Number.isFinite(limit) && limit>0 && points.some(([x])=>x>limit)) {
          const windowed=points.filter(([x])=>x<=limit);
          if(windowed.length>1) for(const [text,data] of [['Full curve',points],['Up to '+limit+' mm',windowed]]) {
            const pick=button(text,()=>{
              for(const b of ranges.children)b.setAttribute('aria-pressed',String(b===pick));
              chart.setOption({series:[{data}]});
            },'activity-range');
            pick.setAttribute('aria-pressed',String(data===points));
            ranges.append(pick);
          }
        }
        resize=new ResizeObserver(()=>{if(host.clientWidth && host.clientHeight)chart?.resize();});
        resize.observe(host);
      } catch { if(!signal.aborted)host.textContent='Preview unavailable. Open the source CSV.'; }
    };
    box.dispose=close;
    return box;
  }
  const values=[
    ['mass_g','Mass','g'],['peak_force_N','Window peak','N'],
    ['full_curve_peak_force_N','Full peak','N'],['displacement_at_peak_mm','At peak','mm'],
    ['peak_force_limit_mm','Window limit','mm'],['full_curve_displacement_at_peak_mm','At full peak','mm'],
    ['side','Arm'],['clearance','Clearance'],['attempts','Attempts'],['geometry','Geometry'],
    ['test_no','Test'],['points','Data points'],['released','Released'],['stage_status','Stage']
  ];
  function record(host,source,run,seen) {
    const block=node('div','activity-record'), v=source.data || {};
    block.append(actor(source.owner));
    const grid=node('dl','activity-values');
    for (const [key,title,unit] of values) {
      const val=v[key];
      if(val==null || val==='' || typeof val==='object') continue;
      const cell=node('div');
      cell.append(node('dt','',title),node('dd','',[val,unit].filter(x=>x!=null).join(' ')));
      grid.append(cell);
    }
    if (grid.childElementCount) block.append(grid);
    const file=window.AX4LABArtifactCatalog?.safeUrl(source.artifact,run);
    if(file && !seen.has(file)) {
      seen.add(file);
      if (/\.(?:png|webp|jpe?g)(?:\?|$)/i.test(file)) {
        const img=node('img','activity-image');
        img.alt='Recorded '+label(source.owner)+' frame'; img.loading='lazy'; img.src=file;
        img.onerror=()=>img.remove();
        block.append(img);
      }
      const csv=/\.csv(?:\?|$)/i.test(file);
      if(csv) block.append(plot(file,v.peak_force_limit_mm));
      link(block,csv?'Source CSV':'Source file',file);
    }
    link(block,label(source.card?.split('.').at(-1)) || 'Record',source.url);
    if(source.data) block.append(raw('Returned fields',v));
    host.append(block);
  }
  function queueSummary(data) {
    if (data.operation!=='experiment.queue.status' || !data.ok || !data.result?.devices || data.result.duplicate) return;
    const devices=Object.values(data.result.devices);
    if (!devices.length) return 'No device queues reported.';
    const active=devices.filter(device=>device?.active_job_id).length;
    return active+' active '+(active===1?'job':'jobs')+' across '+devices.length+' device '+(devices.length===1?'queue.':'queues.');
  }
  function evidence(row, sources, openTranscript) {
    const data=row.result || {}, citations=data.evidence?.items || [];
    const receipt=data.receipt_id || row.receipt_id;
    const run=data.run_id || row.recorded_run_id || data.evidence?.run_id, c=data.cycle || row.cycle || data.evidence?.cycle;
    const issued=receipt || data.operation || row.receipt || data.source || row.transcript_index!=null;
    if(!sources.length && !citations.length && !issued && !row.error) return;
    const block=node('article','turn-row');
    const title=node('div','activity-line');
    title.append(actor(row.target==='recorded'?'recorded':row.target,
      c ? cycleName(c) : data.operation || (citations.length ? 'Sources' : names[row.target])));
    if (row.error || data.ok===false) title.append(state('failed'));
    block.append(title);
    const specimen=sources.find(s=>s.data?.specimen_id)?.data.specimen_id;
    if(run) block.append(node('small','activity-meta',run));
    if(specimen) block.append(node('small','activity-meta',specimen));
    if(row.message && row.target!=='operation') block.append(node('p','activity-question',row.message));
    if(row.error?.detail) block.append(node('p','turn-error',row.error.detail));
    const seen=new Set();
    for(const source of sources) record(block,source,run,seen);
    for(const item of citations) {
      const article=node('div','activity-record');
      link(article,item.title || item.url,item.url,true);
      if(!article.childElementCount) article.append(node('strong','',item.title));
      article.append(node('small','activity-meta',join(item.provider,item.year,item.doi)));
      if(item.snippet) article.append(node('p','',item.snippet));
      block.append(article);
    }
    if(data.source) block.append(node('p','',join(data.source,data.line!=null && 'Line '+data.line,
      data.source_revision && 'Commit '+data.source_revision.slice(0,8),
      data.source_sha256 && 'Template SHA-256 '+data.source_sha256.slice(0,12))));
    if(row.target==='operation' && data.result!=null) block.append(raw('Tool result',data.result));
    if(row.receipt) block.append(raw('Receipt',row.receipt));
    if(row.transcript_index!=null) block.append(button('Runtime transcript',openTranscript));
    const ids={turn:row.turn_id,receipt,transcript_index:row.transcript_index,calls:sources.map(s=>s.call_id).filter(Boolean)};
    block.append(raw('Reference IDs',ids));
    return block;
  }
  function renderStep(step, sources, result, inputs) {
    const fold=group('', 'activity-step');
    fold.dataset.step=step.id || [step.kind,step.owner,step.name,step.offset_ms].join('/');
    if (step.kind==='delegation') fold.dataset.owner=step.owner;
    if (step.kind==='tool') fold.dataset.tool=step.name;
    const head=fold.firstChild;
    if (step.kind==='delegation') head.append(actor(step.owner,join(label(step.owner),step.version)));
    else if(step.kind==='session') head.append(node('span','activity-step-name',
      join('Native session',step.owner==='chat'?'Chat':names[step.owner] || label(step.owner),step.provider)));
    else if(step.kind==='proposal') head.append(node('span','activity-step-name',join('Proposal',step.name)));
    else head.append(node('span','activity-step-name',step.kind==='model' ?
      join('Model',label(step.owner),step.provider) : step.name || 'Tool'));
    head.append(state(step.status),node('time','',duration(step.elapsed_ms)));
    const fields={type:step.kind,name:step.name,owner:step.owner,id:step.id,parent:step.parent,
      started_ms:step.offset_ms,elapsed_ms:step.elapsed_ms,receipt:step.receipt};
    const info=node('div','activity-detail');
    const source=step.id && sources.find(s=>s.call_id===step.id);
    if (step.kind==='tool' && (source || result.operation)) {
      // Archive read tools have no parameters. Explicit tool inputs live only in this tab.
      if (inputs || source) info.append(raw('Arguments',inputs || {}));
      if (source?.data || result.result!=null) info.append(raw('Result',source?.data ?? result.result));
      if (source) link(info,'Source',source.url);
    }
    info.append(raw('Call details',fields));
    fold.append(info);
    const branch=node('div','activity-branch');
    branch.append(fold);
    for (const child of step.children || []) branch.append(renderStep(child,sources,result));
    return branch;
  }

  function accessPanel() {
    const host=el('thread-access');
    let pending=false;
    el('agent-access').ontoggle=async event=>{
      if(!event.target.open || pending) return;
      pending=true;
      host.textContent='Reading module declarations…';
      const [catalog,archive]=await Promise.all(['/api/workbench/catalog','/api/workbench/recorded/catalog']
        .map(url=>read(url).catch(()=>null)));
      pending=false;
      const roles=new Map();
      function add(owner,kind,name) {
        if(!owner) return;
        if(!roles.has(owner)) roles.set(owner,new Map());
        const groups=roles.get(owner);
        if(!groups.has(kind)) groups.set(kind,new Set());
        groups.get(kind).add(name);
      }
      for (const tool of catalog?.operations || []) {
        for (const owner of new Set([tool.owner,...tool.declared_by || []]))
          add(owner,tool.registered?'Module tools':'Unavailable',tool.id);
      }
      for (const a of catalog?.actions || []) add(a.owner,a.dispatch==='checkpoint'?'Owner decisions':'Unavailable',a.name);
      for (const t of archive?.tools || []) add(t.owner,'Recorded reads',t.name);
      host.replaceChildren();
      if(!catalog || !archive) host.append(node('p','thread-idle','Some roles are unavailable. Reopen to refresh.'));
      for (const [owner,groups] of [...roles].sort(([a],[b])=>a.localeCompare(b))) {
        const fold=group('');
        fold.firstChild.append(actor(owner));
        for(const [kind,tools] of groups) {
          fold.append(node('small','activity-meta',kind));
          for(const name of tools) fold.append(node('code','activity-grant',name));
        }
        host.append(fold);
      }
    };
  }
  function reportPicker() {
    const fold=el('research-report'), run=el('research-run');
    if(!fold) return;
    const actions=fold.querySelector('.research-actions'), note=fold.querySelector('[role=status]');
    const [report, download]=actions.querySelectorAll('a');
    let request=0;
    run.onchange=()=>{
      actions.hidden=!run.value;
      if(!run.value) return;
      const path='/api/review/'+encodeURIComponent(run.value)+'/';
      report.href=path+'report';
      download.href=path+'reproduction.zip';
      note.textContent='All recorded cycles · Includes the data and offline analysis code.';
    };
    fold.ontoggle=async()=>{
      const ticket=++request;
      if(!fold.open) return;
      const previous=run.value;
      run.disabled=actions.hidden=true;
      note.textContent='Reading archived studies…';
      try {
        const response=await fetch('/api/review/reports',{cache:'no-store'});
        if(!response.ok) throw Error();
        const {runs}=await response.json();
        if(ticket!==request) return;
        run.replaceChildren(...runs.map(id=>new Option(id,id)));
        if(!runs.length) { note.textContent='No analysis records yet.'; return; }
        if(runs.includes(previous)) run.value=previous;
        run.disabled=false;
        run.onchange();
      } catch {
        if(ticket===request) note.textContent='Studies unavailable. Reopen to retry.';
      }
    };
  }

  function cyclePicker() {
    const fold=el('review-cycle'), run=el('activity-run'), cycle=el('activity-cycle'), ask=el('ask-cycle');
    const note=fold.querySelector('[role=status]');
    let revision=0;
    run.onchange=async()=>{
      const ticket=++revision;
      ask.disabled=cycle.disabled=true;
      cycle.replaceChildren();
      if(!run.value) return;
      note.textContent='Reading recorded cycles…';
      try {
        const record=await read('/api/review/'+encodeURIComponent(run.value)+'/outcomes');
        if(ticket!==revision) return;
        for(const n of record.cycles) cycle.add(new Option(cycleName(n),n));
        if(record.cycles.includes(record.cycle)) cycle.value=record.cycle;
        if(!cycle.value) throw Error();
        cycle.disabled=ask.disabled=false;
        note.textContent='Recorded data only';
      } catch {if(ticket===revision)note.textContent='No recorded cycles for this run.';}
    };
    fold.ontoggle=async()=>{
      if(!fold.open) { revision++; return; }
      const ticket=++revision;
      const old=run.value;
      run.disabled=ask.disabled=cycle.disabled=true;
      note.textContent='Reading saved runs…';
      try{
        const data=await read('/api/review/runs');
        if(ticket!==revision)return;
        run.replaceChildren(...data.runs.map(r=>new Option(r.run_id,r.run_id)));
        if(!run.length) throw Error();
        if(data.runs.some(r=>r.run_id===old))run.value=old;
        run.disabled=false;
        run.onchange();
      } catch { if(ticket===revision)note.textContent='Saved runs unavailable.'; }
    };
    ask.onclick=()=>{note.textContent=window.LiveConversation.selectCycle(run.value,Number(cycle.value)) || '';};
  }

  function drawTasks(host,rows) {
    const byId=new Set(rows.map(t=>t.task_id));
    const children=new Map();
    for(const t of rows) {
      if(!children.has(t.parent_task_id)) children.set(t.parent_task_id,[]);
      children.get(t.parent_task_id).push(t);
    }
    const roots=rows.filter(t=>!byId.has(t.parent_task_id)).reverse();
    const opened=new Set([...host.querySelectorAll('details[open]')].map(n=>n.dataset.task));
    host.replaceChildren();
    const seen=new Set();
    function render(t) {
      seen.add(t.task_id);
      const fold=group('');
      fold.dataset.task=t.task_id;
      fold.open=opened.has(t.task_id);
      fold.firstChild.append(actor(t.module_id),node('span','activity-node',label(t.node_id || t.name)),state(t.status));
      fold.append(node('small','activity-meta',join(t.loop_index!=null && cycleName(t.loop_index+1),t.task_id)));
      if(t.native_sessions) fold.append(node('small','activity-meta',join(
        t.native_sessions+' native session'+(t.native_sessions===1?'':'s'),duration(t.native_ms),
        t.native_proposals && (t.native_proposals+' proposal'+(t.native_proposals===1?'':'s')),
        t.native_errors && (t.native_errors+' incomplete'))));
      for(const [owner,count] of Object.entries(t.native_owners || {})) {
        if(owner!==t.module_id) fold.append(node('small','activity-meta',join('Delegated',label(owner),count)));
      }
      if(t.invocation_id) fold.append(node('small','activity-meta','Invocation · '+t.invocation_id));
      for(const child of children.get(t.task_id) || []) if(!seen.has(child.task_id)) fold.append(render(child));
      return fold;
    }
    for (const t of [...roots,...rows]) if(!seen.has(t.task_id))host.append(render(t));
  }

  // Fetch historical tasks only on demand. Keep them separate from the live run feed.
  function recordedTasks(run,cycle) {
    const fold=group('Recorded tasks · '+cycleName(cycle));
    const host=node('div','recorded-tasks');
    let loading=false, loaded=false;
    fold.append(host);
    fold.ontoggle=async()=>{
      if (!fold.open || loading || loaded) return;
      loading=true;
      host.textContent='Reading recorded tasks…';
      try {
        const response=await read('/api/runs/'+encodeURIComponent(run)+'?tasks_only=true');
        if (!fold.isConnected) return;
        if (response.run_id!==run || !Array.isArray(response.task_snapshots)) throw Error();
        const rows=response.task_snapshots.filter(t=>t.run_id===run && t.loop_index===cycle-1);
        if (rows.length) drawTasks(host,rows);
        else host.textContent='No tasks recorded for this cycle.';
        loaded=true;
      } catch {
        host.textContent='Recorded tasks unavailable. Reopen to retry.';
      } finally {loading=false;}
    };
    return fold;
  }

  // The workflow belongs to the run, independently of any conversation request.
  function runActivity() {
    const host=el('run-work-tree'), section=el('run-work');
    const evaluation=window.AgentEvaluation?.mount(el('agent-evaluation'),
      {node,actor,label,duration,read,group});
    const tasks=new Map();
    let run, frame, pending, synced=false;
    function merge(row) {
      if(!row.task_id || row.run_id!==run) return;
      const prior=tasks.get(row.task_id);
      if(prior && (terminal(prior.status) || (prior.sequence!=null && row.sequence!=null && prior.sequence>=row.sequence)))return;
      tasks.set(row.task_id,row);
      if(tasks.size>200) {
        const ended=[...tasks.values()].find(t=>terminal(t.status));
        tasks.delete(ended?.task_id || tasks.keys().next().value);
      }
      return true;
    }
    function draw() {
      frame=null;
      section.hidden=!tasks.size;
      const rows=[...tasks.values()];
      drawTasks(host, rows);
    }
    function schedule() {
      if (!frame && !el('conversation-harness').hidden) frame=requestAnimationFrame(draw);
    }
    return {
      set(runId) {
        if(runId===run)return;
        run=runId; synced=false; tasks.clear(); host.replaceChildren(); section.hidden=true;
        evaluation?.set(runId);
      },
      event(e) {
        if(run && (!e.run_id || e.run_id===run) && e.payload?.run_id===run) {
          if(merge(e.payload)) {
            schedule();
            if(terminal(e.payload.status))evaluation?.changed();
          }
        }
      },
      async sync(reconnect=false) {
        if(reconnect)synced=false;
        if(el('conversation-harness').hidden || !run) return;
        schedule();
        evaluation?.resume();
        if(synced || pending===run) return;
        const id=pending=run;
        try {
          const data=await read('/api/runs/'+encodeURIComponent(id)+'?tasks_only=true');
          if(run!==id || data.run_id!==id)return;
          for(const row of data.task_snapshots || [])merge(row);
          synced=true; schedule();
        } catch { /* The existing event feed can still supply current tasks. */ }
        finally { if(pending===id)pending=null; }
      }
    };
  }

  function create({project, transcript, glyph}) {
    const feed=el('turn-activity'), papers=el('turn-sources'), progress=el('thread-progress');
    const turns=new Map(), pending=new Map(), run=runActivity();
    let focus='', view='chat';
    const openTranscript=()=>{
      project('harness'); transcript.open=true;transcript.scrollIntoView({block:'start'});
    };
    for(const b of document.querySelectorAll('#live-chat-page .activity-back')) b.onclick=()=>project(view);
    cyclePicker();
    reportPicker();
    accessPanel();

    function select(next,id='') {
      focus=id;view=next;
      el('live-chat-page').dataset.view=next;
      if(next==='chat')return;
      const panel=el('conversation-'+next);
      panel.classList.toggle('activity-focus',!!id);
      panel.querySelector('.activity-back').hidden=!id;
      let target;
      for (const row of panel.querySelectorAll('.turn-row')) {
        row.hidden=Boolean(id && id!==row.dataset.turn);
        if(id && row.dataset.turn===id) target=row;
      }
      if(next==='harness')run.sync();
      if(id) {
        const fold=target?.querySelector('.activity-request');
        if(fold) fold.open=true;
        panel.scrollTop=0;
        target?.focus({preventScroll:true});
      } else panel.scrollTop=0;
    }
    function counts() {
      el('thread-count').textContent=turns.size;
      el('receipt-count').textContent=papers.childElementCount;
    }
    function reset(){
      for(const plot of papers.querySelectorAll('.activity-plot')) plot.parentElement.dispose?.();
      turns.clear(); pending.clear();
      feed.replaceChildren(); papers.replaceChildren();
      progress.hidden=true;
      progress.replaceChildren();
      counts();
      if(focus) select(view);
    }
    function working(row,steps) {
      if(terminal(row.status)) pending.delete(row.turn_id);
      else {
        const now=steps.findLast(s=>s.status==='running');
        const name=now?.owner || (row.target==='recorded'?'orchestrator':row.target);
        const text=!now ? label(row.status) : now.kind==='model' ? 'Generating' :
          now.kind==='delegation' ? 'Reviewing' : now.name || 'Calling tool';
        pending.set(row.turn_id,{name,text});
      }
      progress.hidden=!pending.size;
      progress.replaceChildren();
      for(const [id,item] of pending) {
        const b=button('',()=>project('harness',id),'activity-working');
        b.append(node('i'),actor(item.name),node('span','',item.text));
        progress.append(b);
      }
    }
    function render(row) {
      const id=row.turn_id, data=row.result || {};
      const sources=Array.isArray(data.evidence)?data.evidence:row.evidence_refs || [];
      const {steps,roots}=stepsFor(row);
      const done=terminal(row.status);
      let item=turns.get(id);
      if(!item){
        const event=node('article','turn-row');
        event.tabIndex=-1;
        event.dataset.turn=id;
        item={event,id};
        turns.set(id,item);
        feed.prepend(event);
      }
      const {event}=item;
      const active=view==='harness' && focus===id;
      event.hidden=Boolean(view==='harness' && focus && !active);
      const opened=new Set([...event.querySelectorAll('.activity-step[open]')].map(d=>d.dataset.step));
      const owners=[...new Set(steps.filter(s=>s.kind==='delegation').map(s=>s.owner))];
      const owner=row.target==='recorded'?'orchestrator':row.target;
      const status=row.expired?'expired':data.ok===false?'declined':row.status;
      const head=node('div','activity-line');
      const elapsed=duration(row.trace?.elapsed_ms ?? data.elapsed_ms);
      const stamp=row.timestamp || row.trace?.started_at;
      const time=node('time','',elapsed);
      if(stamp) time.title=new Date(stamp).toLocaleString();
      head.append(actor(owner),state(status),time);
      const fold=group('','activity-request');
      fold.open=active || (!done && !event.children.length) || !!event.querySelector(':scope > details[open]');
      const question=row.message || data.operation || row.operation;
      const brief=node('span','request-title',join(cycleName(data.cycle || row.cycle),question) || label(row.target));
      const summary=fold.firstChild;
      summary.append(head,brief);
      if(owners.length) summary.append(node('span','request-roles',owners.map(label).join('  ·  ')));
      const content=node('div','activity-trace');
      if(stamp) content.append(node('small','activity-meta',new Date(stamp).toLocaleString()));
      if(row.error?.detail) content.append(node('p','turn-error',row.error.detail));
      for(const s of roots)content.append(renderStep(s,sources,data,row.inputs));
      if(row.trace?.omitted)content.append(node('small','activity-meta',row.trace.omitted+' more steps'));
      if(!roots.length)content.append(node('small','activity-meta',data.source || (done?'No call details reported.':'Waiting for the owner…')));
      content.append(raw('Request ID',{turn_id:id,target:row.target,run_id:data.run_id || row.run_id}));
      fold.append(content);
      event.replaceChildren(fold);
      for(const d of event.querySelectorAll('.activity-step')) d.open=opened.has(d.dataset.step);
      if(done){
        item.owners=owners;
        item.elapsed=elapsed;
        item.owner=owner;
        item.cycle=cycleName(data.cycle || row.cycle || data.evidence?.cycle);
        if (row.target==='recorded') {
          item.recordedRun=data.run_id || row.recorded_run_id;
          const cycle=data.cycle || row.cycle;
          if(item.recordedRun && cycle)content.append(recordedTasks(item.recordedRun,cycle));
        }
        const paper=evidence(row,sources,openTranscript);
        if(paper) {
          paper.tabIndex=-1;
          paper.dataset.turn=id;
          paper.hidden=Boolean(view==='evidence' && focus && focus!==id);
          paper.append(button('View request',()=>project('harness',id)));
          papers.prepend(paper);
          item.paper=paper;
          content.append(button('View evidence',()=>project('evidence',id)));
        }
        if(row.target==='orc') content.append(button('Runtime transcript',openTranscript));
      }
      working(row,steps); counts();
      return item;
    }
    function inspect(reply,item) {
      if(!item?.event.isConnected || reply.dataset.request===item.id)return;
      const {id,owner,owners=[],elapsed,cycle,event,paper}=item;
      reply.dataset.request=id;
      const header=reply.querySelector('header');
      const badge=actor(owner);
      header.querySelector('img')?.remove();
      header.querySelector('strong')?.replaceWith(badge);
      const inspect=button('',()=>project('harness',id),'thread-inspect');
      inspect.title='Inspect request'+(elapsed?' · '+elapsed:'');
      inspect.setAttribute('aria-label','Inspect request');
      inspect.append(glyph('route'));
      header.append(inspect);
      if(owners.length || cycle) {
        const row=node('div','activity-authors');
        if(cycle) {
          const target=node('small','',item.recordedRun ? 'Recorded · '+cycle : cycle);
          if(item.recordedRun) target.title=item.recordedRun;
          row.append(target);
        }
        for(const role of owners) {
          const ownerLink=button('',()=>{
            project('harness',id);
            const assignment=[...event.querySelectorAll('.activity-step[data-owner]')].find(n=>n.dataset.owner===role);
            const tool=assignment?.parentElement.querySelector('.activity-step[data-tool]');
            if(tool) tool.open=true;
            assignment?.firstChild.focus({preventScroll:true});
            assignment?.scrollIntoView({block:'center'});
          },'activity-owner');
          ownerLink.append(actor(role));row.append(ownerLink);
        }
        header.after(row);
      }
      if(paper) reply.append(button('Evidence',()=>project('evidence',id),'thread-link activity-evidence'));
      event.querySelector('.activity-trace').append(button('Show in Chat',()=>{
        project('chat'); reply.scrollIntoView({block:'center'}); inspect.focus({preventScroll:true});
      }));
    }
    return {select,render,reset,inspect,run,progress};
  }
  window.AX4LABLiveActivity={create,queueSummary};
})();
