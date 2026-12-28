import {replay} from './lab_replay.js?v=3';
import {mission,motionSample} from './lab_activity.js';
const el = id => document.getElementById(id);
const frame = document.querySelector('iframe');
const query = new URLSearchParams(location.search);
const standalone = !query.has('workbench') && !query.has('run_id');
const scene = new URL('http://127.0.0.1:8795/?hud=1');
if (location.hostname === 'localhost') scene.hostname = 'localhost';

let sceneReady=false, sceneTimeout;
function unavailable(){
  el('loading').hidden=true;
  frame.hidden=true;
  el('missing').hidden=false;
}
async function loadScene() {
  sceneReady = false;
  clearTimeout(sceneTimeout);
  el('missing').hidden=true;
  el('loading').hidden=false;
  try {
    await fetch(new URL('/api/layout', scene), {mode:'no-cors', signal:AbortSignal.timeout(5000)});
    el('missing').hidden = true;
    frame.hidden = false;
    sceneTimeout=setTimeout(unavailable,45000);
    frame.src = scene.href;
  } catch {
    unavailable();
  }
}
el('retry').onclick = loadScene;
loadScene();

const runs = el('run'), cycles = el('cycle'), status = el('status'), ask = el('ask');
const details = document.querySelector('details');
let pending = null;
// Both the overlay and the agent strip use the owner's compact HTTP projection.
const agentNames = {
  orchestrator:'Orchestrator', design:'Design', specimen:'Specimen', vision:'Vision',
  manipulation:'Manipulation', equipment:'Equipment', analysis:'Analysis',
  knowledge:'Knowledge', bo:'Optimization', guardian:'Guardian',
};
const human = value => String(value ?? '').replaceAll('_',' ').replace(/^./, c=>c.toUpperCase());
const withUnit = (n, unit) => Number.isFinite(n) ? String(Number(n.toFixed(2)))+' '+unit : '';
const count = n => n == null ? '' : n+' attempt'+(n === 1?'':'s');
const join = (...words) => words.filter(x=>x!=='' && x!=null).join(' · ');
let current, selected, waiting, hudTimer, livePrint, visible = true;
let replaying=false, parentContext=null;
const archive=replay(el,view=>publishScene('replay',view?.notes||{},view?.station,{},view));

// The workbench reads owner APIs. The renderer receives only projected fields.
// Keep the physical stream separate from run evidence, even while idle.
let deviceTimer,deviceRead,motionTimer,motionRead,streaming=false;
async function readMotion(){
  const request=motionRead=new AbortController();
  const timeout=setTimeout(()=>request.abort(),2200);
  let packet=null;
  try{
    const res=await fetch('/api/manipulation/mtc/status',{cache:'no-store',signal:request.signal});
    if(res.ok)packet=motionSample(await res.json());
  } catch { /* Stale positions expire in the 3D viewer. */ }
  finally{
    clearTimeout(timeout);
    if(request===motionRead && streaming) {
      frame.contentWindow.postMessage({type:'ax4lab.lab.motion',packet},scene.origin);
      motionTimer=setTimeout(readMotion,!packet?3500:packet.action || packet.held?350:1000);
    }
  }
}
function setStream(on) {
  on=on && sceneReady && visible && !document.hidden && !replaying;
  if(streaming===on) return;
  streaming=on;
  clearTimeout(deviceTimer);
  deviceRead?.abort();
  deviceRead=null;
  clearTimeout(motionTimer);
  motionRead?.abort();
  motionRead=null;
  if(on){readDevices();readMotion();}
}
async function readDevices(){
  const request=deviceRead=new AbortController();
  const timeout=setTimeout(()=>request.abort(),3500);
  try {
    const res=await fetch('/api/virtual-lab/telemetry',{signal:request.signal,cache:'no-store'});
    if(!res.ok) return;
    const packet=await res.json();
    if(request===deviceRead && packet.schema==='ax4lab.lab-telemetry.v1')
      frame.contentWindow.postMessage({type:'ax4lab.lab.telemetry',packet},scene.origin);
  } catch { /* The scene expires each channel independently. */ }
  finally {
    clearTimeout(timeout);
    if(request===deviceRead && streaming) deviceTimer=setTimeout(readDevices,1000);
  }
}
function publishScene(scope,notes,station,activity={},evidence=current,tasks=evidence?.tasks || {}){
  setStream(['live','monitor'].includes(scope) && el('drawer').hidden);
  if (sceneReady) frame.contentWindow.postMessage({type:'ax4lab.lab.hud',scope,notes,station,activity,
    mission:mission(scope,evidence,el('drawer').hidden?parentContext:null),
    run_id:evidence?.run_id || (scope==='replay'?null:parentContext?.runId),
    cycle:evidence?.cycle ?? (['live','virtual'].includes(scope) && parentContext?.cycle!=null?parentContext.cycle+1:null),
    tasks},scene.origin);
}
function source(value,kind=''){
  el('source').textContent=value;
  el('source').dataset.kind=kind;
}
function remaining(epoch){
  const seconds=epoch-Date.now()/1000;
  if(!Number.isFinite(seconds)) return '';
  return seconds<=0 ? 'ETA pending' : '~'+Math.ceil(seconds/60)+' min';
}
function queueNotes(q,notes,activity){
  for(const [station,row] of Object.entries(q?.printers || {})){
    const fresh=Number.isFinite(row.sampled_at) && Math.abs(Date.now()/1000-row.sampled_at)<60;
    const value=fresh && Number.isFinite(row.percent) ? row.percent : null;
    const percent=value==null?'':value+'%';
    activity[station]={running:row.status==='printing' && !q.hold,percent:value};
    notes[station]=[join('#'+row.ordinal,human(row.status)),join(percent,remaining(row.finish_s))];
  }
  const panel=el('dispatch');
  panel.hidden=!q;
  if(!q) return;
  panel.replaceChildren();
  const add=(label,value)=>{
    const part=document.createElement('span'), b=document.createElement('b');
    b.textContent=value;
    part.append(label,b);
    panel.append(part);
  };
  add(q.virtual?'Virtual series':'Accepted',q.completed+' / '+q.limit);
  for(const [id,label] of [['printer_left','Printer L'],['printer_right','Printer R']]){
    const text=notes[id]?.filter(Boolean).join(' · ');
    add(label,text || (q.unavailable?.includes(id)?'Unavailable':'Unassigned'));
  }
  if(q.testing) add('Test cell','#'+q.testing.ordinal);
  if(q.next_pickup) add('Next pickup','#'+q.next_pickup);
  if(q.finish_s && !q.hold) add('Est. finish',new Date(q.finish_s*1000).toLocaleString('en-GB',{
    day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}));
}
function clearMonitor(){
  clearTimeout(hudTimer);
  waiting?.abort();
  waiting=null;
  current=null;
  selected=null;
  el('source').title='';
  el('dispatch').hidden=true;
  el('agents').hidden=true;
  el('agent-detail').textContent='';
  el('hint').hidden=false;
  if(replaying)publishScene('replay',{},null);
  else sendOverlay();
}
function useReplay(on){
  if (pending) return;
  replaying=on;
  archive.close();
  clearMonitor();
  el('history').setAttribute('aria-pressed',String(on));
  el('monitor').setAttribute('aria-pressed',String(!on));
  el('archive').hidden=!on;
  el('drawer').hidden=true;
  el('review').setAttribute('aria-expanded','false');
  el('hint').textContent=on?'Recorded events · Current layout · No joint replay':'Select a station to focus · Drag to orbit · Scroll to zoom';
  document.querySelector('.legend').hidden=on;
  if(on){
    source('Recorded','recorded');
    archive.open(query.get('run_id'));
  } else {sendOverlay();updateHud();}
}
el('history').onclick=()=>useReplay(true);
el('monitor').onclick=()=>useReplay(false);
function printProgress(printer) {
  if (current?.scope!=='live' || livePrint?.runId!==current.run_id || !printer.name ||
      printer.name!==livePrint.name || printer.existing_specimen || ['skipped','lower_only'].includes(printer.action) ||
      printer.stage_status!=='running') return '';
  return join(Number.isFinite(livePrint.progress)?livePrint.progress+'%':'',
              livePrint.layer!=null?'Layer '+livePrint.layer:'');
}
function describe(owner, a) {
  const status = human(a.stage_status);
  switch(owner) {
    case 'orchestrator': return join(status, human(a.stage), human(a.source));
    case 'design': return join(human(a.geometry), a.dimensions_mm?.join(' × ') && a.dimensions_mm.join(' × ')+' mm',
        a.cell_size_mm != null ? 'Cell '+withUnit(a.cell_size_mm,'mm') : '',
        a.wall_thickness_mm != null ? 'Wall '+withUnit(a.wall_thickness_mm,'mm') : '') || status;
    case 'specimen': return join(a.name, printProgress(a), a.job && 'Job '+a.job, a.action==='lower_only'?'Lower bed only':human(a.action), status);
    case 'vision': return join(status, count(a.attempts), a.released===true?'Fixture cleared':'',
      a.frame_at && 'Frame '+new Date(a.frame_at).toLocaleTimeString('en-GB'));
    case 'manipulation': return join(a.side && human(a.side)+' arm', count(a.attempts), human(a.last_operation), human(a.clearance) || status);
    case 'equipment': return join(a.test_no, a.points && a.points+' points', a.curve_source?.toUpperCase(), status);
    case 'analysis': return join(withUnit(a.mass_g,'g'),Number.isFinite(a.peak_force_N)?'Window '+withUnit(a.peak_force_N,'N'):'',
      Number.isFinite(a.full_curve_peak_force_N)?'Full '+withUnit(a.full_curve_peak_force_N,'N'):'') || status;
    case 'bo': return join(human(a.phase), a.proposal===true?'Proposal ready':a.proposal===false?'No proposal':'') || status;
    case 'guardian': return join(human(a.decision) || status, count(a.attempts));
    default: return join(status, count(a.attempts));
  }
}
function sendOverlay() {
  if (replaying) return;
  const a=current?.agents, notes={}, activity={}, tasks={};
  if(a) {
    const printer=a.specimen, side=a.manipulation.side;
    if (['printer_left','printer_right'].includes(printer.station)) {
      const reading=printProgress(printer);
      tasks[printer.station]={device:printer.name,geometry:a.design.geometry,job:printer.job,
        action:printer.action,status:printer.stage_status};
      activity[printer.station]={running:printer.stage_status==='running',
        percent:reading && Number.isFinite(livePrint?.progress)?livePrint.progress:null};
      notes[printer.station]=[reading || (printer.action==='lower_only'?'Lower bed':human(printer.action || printer.stage_status)),
        join(human(a.design.geometry), printer.job && '#'+printer.job)];
    }
    if (['left','right'].includes(side)) notes[side+'_arm']=[
      human(a.manipulation.clearance || a.manipulation.last_operation || a.manipulation.stage_status), count(a.manipulation.attempts)];
    if(['left','right'].includes(side)) tasks[side+'_arm']={action:a.manipulation.last_operation,
      status:a.manipulation.stage_status,attempts:a.manipulation.attempts,clearance:a.manipulation.clearance};
    tasks.scale={mass_g:a.analysis.mass_g};
    tasks.utm={peak_force_N:a.analysis.peak_force_N,full_curve_peak_force_N:a.analysis.full_curve_peak_force_N,
      action:a.equipment.last_operation,status:a.equipment.stage_status,test:a.equipment.test_no,points:a.equipment.points};
    notes.scale = [withUnit(a.analysis.mass_g,'g')];
    notes.utm = [Number.isFinite(a.analysis.peak_force_N) ? 'Peak '+withUnit(a.analysis.peak_force_N,'N') : human(a.equipment.last_status),
      a.vision.released===true?'Fixture clear':human(a.equipment.last_operation)];
  }
  if(current?.scope==='live' && a?.orchestrator.stage_status==='running'){
    const stage=a.orchestrator.stage;
    if(stage==='equipment') activity.utm={running:true};
    if(stage==='manipulation' && ['left','right'].includes(a.manipulation.side))
      activity[a.manipulation.side+'_arm']={running:true};
    if(a.manipulation.last_operation==='mass' && a.manipulation.last_status==='running')
      activity.scale={running:true};
  }
  queueNotes(current?.workcell,notes,activity);
  for(const [id,row] of Object.entries(current?.workcell?.printers || {}))
    tasks[id]={ordinal:row.ordinal,status:row.status,geometry:row.geometry_type,finish_s:row.finish_s};
  const active=parentContext?.runId && !['idle','complete'].includes(parentContext.stage) && el('drawer').hidden;
  const scope=current?.simulated?'virtual':current?.scope||(!el('drawer').hidden?'recorded':
    active?(parentContext.mode==='test'?'virtual':'live'):'monitor');
  publishScene(scope,notes,null,activity,current,tasks);
}
window.addEventListener('message',event=>{
  if(event.origin!==scene.origin || event.source!==frame.contentWindow) return;
  if(event.data?.type==='ax4lab.lab.ready') {
    clearTimeout(sceneTimeout);
    sceneReady=true;
    el('missing').hidden=el('loading').hidden=true;
    frame.hidden=false;
    if(replaying) archive.refresh(); else sendOverlay();
  }
  if(event.data?.type==='ax4lab.lab.failed') {clearTimeout(sceneTimeout);unavailable();}
  if(event.data?.type==='ax4lab.lab.focus' && current) {
    const {id}=event.data;
    const owners={left_arm:'manipulation',right_arm:'manipulation',utm:'equipment',
      scale:'analysis',printer_left:'specimen',printer_right:'specimen'};
    selected=Object.hasOwn(owners,id)?owners[id]:null;
    renderAgents();
  }
});
function renderAgents() {
  const group=el('agents'), text=el('agent-detail');
  if(replaying) return;
  group.hidden=!current;
  el('hint').hidden=Boolean(current);
  group.replaceChildren();
  text.textContent='';
  sendOverlay();
  if (!current) return;
  const a=current.agents;
  const owner=selected || (agentNames[a.orchestrator.stage]?a.orchestrator.stage:'orchestrator');
  const show = id => {
    selected=id;
    for(const node of group.children) node.setAttribute('aria-pressed',String(node.dataset.owner===id));
    text.textContent=join(agentNames[id],describe(id,a[id]));
  };
  for (const [id,name] of Object.entries(agentNames)) {
    const b=document.createElement('button'), icon=document.createElement('img');
    icon.src='/static/live_gui_icons/'+id+(id==='orchestrator'?'':'_agent')+'.svg';
    icon.alt='';
    b.append(icon);
    b.setAttribute('aria-label',name);
    b.title=name+' · '+describe(id,a[id]);
    b.dataset.owner=id;
    b.dataset.status=a[id].stage_status;
    b.onclick=()=>show(id);
    group.append(b);
  }
  const pinned=selected;
  show(owner);
  selected=pinned;
}
async function updateHud() {
  clearTimeout(hudTimer);
  if (replaying || !visible || document.hidden) return;
  const review=!el('drawer').hidden;
  const run=review ? runs.value : query.get('run_id');
  const cycle=review ? cycles.value : null;
  waiting?.abort();
  waiting=null;
  if ((!standalone && !run) || (review && !cycle) ||
      (!review && (query.has('workbench') && !parentContext || ['idle','complete'].includes(parentContext?.stage)))) {
    clearMonitor();
    source(review?'Cycle review':'Standby');
    return;
  }
  const request=waiting=new AbortController();
  const params=new URLSearchParams({run_id:run});
  if (cycle) params.set('cycle',cycle);
  try {
    const url=standalone && !review ? '/api/virtual-lab/monitor' : '/api/virtual-lab/hud?'+params;
    const r=await fetch(url,{signal:request.signal,cache:'no-store'});
    if (!r.ok) throw new Error('No agent evidence');
    const data=await r.json();
    if (waiting!==request || (run && data.run_id!==run)) return;
    if(!review && parentContext && (data.scope!=='live' ||
        (data.cycle!==parentContext.cycle+1 || data.agents?.orchestrator?.stage!==parentContext.stage ||
        (parentContext.specimen_id && data.specimen_id && data.specimen_id!==parentContext.specimen_id)))){
      hudTimer=setTimeout(updateHud,1200);
      return;
    }
    if (data.scope==='idle') {
      clearMonitor();
      source('Standby');
      hudTimer=setTimeout(updateHud,5000);
      return;
    }
    current={...data,agents:Object.fromEntries(Object.keys(agentNames).map(id=>[id,data.agents?.[id]||{}]))};
    current.simulated=data.scope==='live' && (data.workcell?.virtual || parentContext?.mode==='test' || data.mode==='test');
    const label=current.simulated?'Test':human(data.scope);
    source(label+' · Cycle '+data.cycle,data.scope);
    el('source').title=data.run_id;
  } catch {
    if (waiting!==request) return;
    current=null;
    source('No cycle data');
  }
  renderAgents();
  if (!review && (current?.scope==='live' || (!current && (standalone || parentContext?.stage))))
    hudTimer=setTimeout(updateHud,current ? 2000 : 4000);
}
function visibility(){
  if(!visible || document.hidden){
    setStream(false);archive.pause();clearTimeout(hudTimer);
    waiting?.abort();waiting=null;
  } else if(!replaying && (!current || current.scope==='live')) {
    sendOverlay();
    updateHud();
  }
}
new IntersectionObserver(([entry])=>{
  if (visible===entry.isIntersecting) return;
  visible=entry.isIntersecting;
  visibility();
}).observe(document.body);
document.addEventListener('visibilitychange',visibility);

function clearAnswer() {
  el('answer').textContent = '';
  el('fields').replaceChildren();
  el('sources').replaceChildren();
  el('trace').replaceChildren();
  details.hidden = true;
  status.textContent = '';
}

async function get(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error('No recorded evidence for this selection.');
  return response.json();
}

async function selectRun() {
  const run = runs.value;
  waiting?.abort();
  waiting=null;
  current=null;
  renderAgents();
  cycles.replaceChildren();
  clearAnswer();
  ask.disabled = true;
  el('scope').textContent = run;
  if (!run) return;
  try {
    const record = await get('/api/review/' + encodeURIComponent(run) + '/outcomes');
    if (runs.value !== run) return;
    for (const cycle of record.cycles) cycles.add(new Option('Cycle ' + cycle, cycle));
    if (record.cycle) cycles.value = String(record.cycle);
    if (!cycles.value) throw new Error('No recorded cycles.');
    ask.disabled = false;
  } catch (err) {
    if (runs.value === run) status.textContent = err.message;
  } finally { if(runs.value===run) updateHud(); }
}

async function openReview(open) {
  if(open && replaying)useReplay(false);
  el('drawer').hidden = !open;
  if(open) setStream(false);
  el('review').setAttribute('aria-expanded', String(open));
  if(!open || runs.options.length || pending){updateHud();return;}
  clearMonitor();
  source('Cycle review','recorded');
  status.textContent = 'Loading recorded runs…';
  try {
    const {runs: list} = await get('/api/review/runs');
    for (const item of list) runs.add(new Option(item.run_id, item.run_id));
    if (!runs.options.length) throw new Error('No runs recorded yet.');
    const current = query.get('run_id');
    if (list.some(item => item.run_id === current)) runs.value=current;
    await selectRun();
  } catch (err) {
    status.textContent = err.message;
    updateHud();
  }
}
window.addEventListener('message', event => {
  if (event.origin !== location.origin || event.source !== parent) return;
  if (event.data?.type==='ax4lab.lab.answer') {
    const result = event.data.result;
    if (result?.run_id === runs.value && result.cycle === Number(cycles.value)) {
      clearAnswer();
      displayAnswer(result);
    }
    return;
  }
  if (event.data?.type==='ax4lab.lab.print') {
    livePrint=event.data;
    if(current?.scope==='live') renderAgents();
    return;
  }
  if(event.data?.type==='ax4lab.lab.run') {
    if(query.get('run_id')!==event.data.runId) {
      parentContext=livePrint=null;
      query.set('run_id',event.data.runId || '');
      if (!replaying && el('drawer').hidden) clearMonitor();
    }
  }
  if(event.data?.type==='ax4lab.lab.context') {
    const data=event.data;
    if(query.get('run_id')!==(data.runId||'')) return;
    const prev=parentContext;
    parentContext=data;
    if(!replaying && el('drawer').hidden) {
      const changed=!prev || ['runId','stage','cycle','mode','specimen_id'].some(k=>prev[k]!==data[k]);
      if(changed)current=null;
      sendOverlay();
      if(changed || data.paused!==prev.paused)updateHud();
    }
  }
});
el('review').onclick = () => openReview(el('drawer').hidden);
el('close').onclick = () => openReview(false);
runs.onchange = selectRun;
cycles.onchange = () => { clearAnswer(); updateHud(); };

function link(label, path) {
  const url = new URL(path, location.href);
  if (url.origin !== location.origin ||
      !(url.pathname.startsWith('/api/review/') || url.pathname==='/api/virtual-lab/hud')) return;
  const node = document.createElement('a');
  node.textContent = label + ' ↗';
  node.target = '_blank';
  node.rel = 'noopener';
  node.href = url;
  el('sources').append(node);
}

function displayAnswer(result) {
  status.textContent = 'Cycle ' + result.cycle + ' · ' + (result.elapsed_ms/1000).toFixed(1) + ' s';
  el('answer').textContent = result.answer.replace(/\*\*([^*\n]+)\*\*/g, '$1');
  for (const item of result.evidence) {
    const fields = item.owner === 'analysis' ? [
      ['Mass', 'mass_g', 'g'], ['Window peak', 'peak_force_N', 'N'], ['Full curve', 'full_curve_peak_force_N', 'N']
    ] : item.owner==='manipulation' ? [['Attempts','attempts',''], ['Clearance', 'clearance','']] : [[agentNames[item.owner],'stage_status','']];
    for (const [label, key, unit] of fields) {
      const name = document.createElement('dt'), value = document.createElement('dd');
      name.textContent = label;
      value.textContent = item.data[key] == null ? '—' : [item.data[key], unit].join(' ').trim();
      el('fields').append(name, value);
    }
    link(agentNames[item.owner]+' · '+human(item.card.split('.')[1]), item.url);
    if (item.artifact) link(item.owner==='vision'?'Source frame':'Source CSV', item.artifact);
  }
  for (const call of result.calls) {
    const row = document.createElement('p');
    const version = result.tasks.find(task => task.task_id === call.task_id)?.version;
    row.textContent = [call.owner, version, call.tool, call.status].join(' · ');
    el('trace').append(row);
  }
  details.hidden = !result.calls.length;
}

const sharedChat = query.has('workbench') && parent !== window &&
  document.referrer.startsWith(location.origin + '/') && parent.LiveConversation?.selectCycle;
if (sharedChat) {
  el('question').hidden = true;
  el('question').required = false;
  ask.textContent = 'Ask in chat';
}
document.querySelector('form').onsubmit = async event => {
  event.preventDefault();
  if (sharedChat && cycles.value) {
    status.textContent = sharedChat(runs.value, Number(cycles.value)) || 'Selected in Chat.';
    return;
  }
  const question = el('question').value.trim();
  if (!question || pending || !cycles.value) return;
  clearAnswer();
  status.textContent = 'Reviewing the selected cycle…';
  pending = new AbortController();
  const inputs = [runs, cycles, ask, el('question')];
  inputs.forEach(input => input.disabled = true);
  try {
    const response = await fetch('/api/workbench/recorded/' + encodeURIComponent(runs.value) + '/turns', {
      method:'POST', signal:pending.signal, headers:{'Content-Type':'application/json'},
      body:JSON.stringify({cycle:Number(cycles.value),question}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Review unavailable.');
    displayAnswer(result);
  } catch (err) {
    status.textContent = err.message;
  } finally {
    pending = null;
    inputs.forEach(input => input.disabled = false);
  }
};
addEventListener('pagehide',()=>setStream(false));
if(query.has('embedded')) document.querySelector('#bar nav a').hidden=true;
if(query.has('review')) openReview(true);
else if(query.has('replay')) useReplay(true);
else updateHud();
