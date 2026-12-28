// Presentation only. World anchors, typed measurements and freshness are
// shared with spatial renderers through hud_data.js.
import {isArchive} from './hud_data.js';

const names = {finish:'Finished',finished:'Finished',running:'Running',pause:'Paused',
  waiting:'Awaiting reading',holding:'Held',tracking:'Tracking',receiving:'Receiving',
  stale:'Last sample',no_signal:'No signal',unbound:'Unassigned',ambiguous:'Multiple devices',
  recorded:'Recorded',virtual:'Virtual bridge',replay:'Replay'};
const human = s => names[s] || String(s||'').replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());
const join = (...a)=>a.filter(x=>x!=null && x!=='').join(' · ');
const format = (v,n=1) => !Number.isFinite(v)?'—':v.toFixed(n).replace(/^-0(?=\.0+$|$)/,'0');
const time = x=>Number.isFinite(x)?new Date(x*1000).toLocaleTimeString('en-GB'):'';
const reading = (m,digits=1) => !m?'—':format(m.value,digits)+(m.unit==='deg'?'°':
  (m.unit && !['°C','%'].includes(m.unit)?' ':'')+m.unit);
const shortJob = job=>String(job || '').replace(/^[a-f0-9]{32}[._-]/i,'').replace(/^lower-bed$/,'Lower bed');
const length = x=>format(x*1000,1);
export function text(node,value){
  const next=String(value ?? '');
  if(node.textContent===next) return false;
  node.textContent=next;
  return true;
}
function temperature(m,target) {
  if(!m) return '';
  return format(m.value,0)+(target?.value>0?' / '+format(target.value,0):'')+'°C';
}
export function summary(row,frame) {
  const m=row.metrics;
  if(isArchive(frame.scope)) return [human(row.state),row.highlight?'Selected event':''];
  if(row.kind==='printer') {
    const hot=m.nozzle_c && m.bed_c;
    const progress=m.progress && ['running','printing','pause','paused'].includes(row.state);
    return [join(row.state==='running'?'Printing':human(row.state),progress?reading(m.progress,0):''),hot?
      'Nozzle '+format(m.nozzle_c.value,0)+'° · Bed '+format(m.bed_c.value,0)+'°':'Bed Z '+reading(m.bed_z),
      hot?'Bed Z '+reading(m.bed_z):'D555 · '+human(row.tracking)];
  }
  if(row.kind==='arm') return [row.live?'TCP Z '+length(row.anchor.position_m[2])+' mm':human(row.state),
    m.j2?'J2 '+reading(m.j2):'Model pose',m.jaw1?'Jaw 1 '+reading(m.jaw1):''];
  if(row.kind==='scale') return [row.live?reading(m.weight,2):human(row.state),
    'Pan Z '+reading(m.pan_z),row.link==='connected'?'CAS · Connected':'CAS · '+human(row.link)];
  return [join((m.gap?.source==='serial'?'Gap ':m.gap?.source==='last_sample'?'Last ':'Model ')+reading(m.gap)),
    m.load?(row.live?'Load ':'Last ')+reading(m.load,2):human(row.state),
    m.disp1?'D1 '+reading(m.disp1,2):''];
}

function entries(row,frame){
  const m=row.metrics, t=row.task, groups=[];
  const section=(title,...items)=>{
    items=items.filter(([,v])=>v!=null && v!=='');
    if(items.length) groups.push([title,items]);
  };
  if(!isArchive(frame.scope)){
    if(row.kind==='printer'){
      section('Print job',['Printer',row.device],['File',shortJob(row.job)],
        ['Layer',m.layer && join(m.layer.value+(m.layers?' / '+m.layers.value:''))],
        ['Remaining',m.remaining && reading(m.remaining,0)]);
      section('Temperatures',['Nozzle',temperature(m.nozzle_c,m.nozzle_target_c)],
        ['Bed',temperature(m.bed_c,m.bed_target_c)],['Chamber',temperature(m.chamber_c)]);
      section('Build plate',['Height from support',reading(m.bed_z)],['D555',human(row.tracking)]);
    } else if(row.kind==='arm'){
      section(row.live?'Joint angles':'Last joint angles',...[1,2,3,4,5,6].map(i=>['J'+i,reading(m['j'+i])]));
      section('Gripper',['Tool',human(row.anchor.tool)],['Jaw 1 travel',reading(m.jaw1)],['Jaw 2 travel',reading(m.jaw2)]);
    } else if(row.kind==='utm'){
      section('Indicator',['Disp. 1',m.disp1 && reading(m.disp1,2)],['Disp. 2',m.disp2 && reading(m.disp2,2)],
        ['Range',m.load_range && reading(m.load_range,0)],['Signal quality',human(row.quality)]);
      section('Platens',['Gap',reading(m.gap)],['Gap source',human(m.gap?.source)],
        ['Upper Z',reading(m.upper_z)],['Lower Z',reading(m.lower_z)]);
    } else {
      section('Balance',['Serial link',human(row.link)],['Stability',row.stable==null?'':row.stable?'Stable':'Unstable'],
        ['Pan Z',reading(m.pan_z)],['Reference','Tabletop']);
    }
  }
  const at=Date.parse(t.at)/1000;
  section(frame.cycle?'Cycle '+frame.cycle:'Task',['Event at',time(at)],['Action',human(t.action)],
    ['Status',human(t.status)],['Test',t.test],['Data points',t.points],
    ['Printer',t.device],['Queue',t.ordinal],['Geometry',human(t.geometry)],
    ['Job',t.job],['Attempts',t.attempts],['Clearance',human(t.clearance)],
    ['Progress',m.cycle_progress && reading(m.cycle_progress,0)],
    ['Mass',m.cycle_mass && reading(m.cycle_mass,2)],
    ['Peak',m.peak && reading(m.peak,2)],['Full peak',m.full_peak && reading(m.full_peak,2)]);
  return groups;
}

function hero(row,frame) {
  const m=row.metrics;
  if(isArchive(frame.scope)) {
    if(m.cycle_mass) return ['Mass',reading(m.cycle_mass,2)];
    if(m.peak) return ['Peak force',reading(m.peak,2)];
    return [row.highlight?'Event':'Cycle '+(frame.cycle||'—'),human(row.task.action)||row.notes[0]||'No event yet'];
  }
  if(row.kind==='printer') return m.progress?
    [row.live?'Job progress':'Last progress',reading(m.progress,0),m.progress.value]:['Bed height',reading(m.bed_z)];
  if(row.kind==='utm') return [row.live || !m.load?'Load':'Last load',reading(m.load,2)];
  if(row.kind==='arm') return [row.live?'TCP height':'Model TCP height',length(row.anchor.position_m[2])+' mm'];
  return [row.live?'Mass':m.weight?'Last mass':'Mass',reading(m.weight,2)];
}

function node(parent,tag,content){
  const n=document.createElement(tag);
  n.textContent=content??'';
  parent.append(n);
  return n;
}

// Sample windows use original timestamps. No interpolation over missing samples,
// paused playbacks or stale feeds. Keep at most one minute per station.
const traces={
  arm:{j2:'J2',j1:'J1',j3:'J3',j4:'J4',j5:'J5',j6:'J6',jaw1:'Jaw 1',jaw2:'Jaw 2'},
  utm:{load:'Load',gap:'Gap',disp1:'Disp. 1',disp2:'Disp. 2'},
  printer:{nozzle_c:'Nozzle',bed_c:'Bed',chamber_c:'Chamber'},
};
export function recordTrace(row,history,frame){
  const keys=traces[row.kind];
  if(isArchive(frame.scope) || !keys){history.length=0;return;}
  while(history.length && frame.timestamp-history[0].at>60) history.shift();
  const fresh=Object.keys(keys).filter(key=>{
    const m=row.metrics[key];
    return Number.isFinite(m?.sampled_at) && ['serial','mqtt','joint_state'].includes(m.source)
      && (m.source!=='joint_state' || row.live);
  });
  if(!fresh.length)return;
  const at=Math.max(...fresh.map(k=>row.metrics[k].sampled_at));
  if(history.length && at-history.at(-1).at<.23)return;
  const channels=Object.fromEntries(fresh.map(k=>[k,row.metrics[k]]));
  history.push({at,channels});
  if(history.length>260) history.shift();
}
function trace(panel,row,history,frame){
  panel.hidden=!history.length;
  if(panel.hidden)return;
  const selector=panel.querySelector('select'),labels=traces[row.kind];
  const keys=Object.keys(labels).filter(k=>history.some(p=>p.channels[k]));
  const signature=row.id+' '+keys.join(' ');
  if(selector.dataset.options!==signature){
    const previous=selector.value;
    selector.replaceChildren(...keys.map(k=>new Option(labels[k],k)));
    if(keys.includes(previous)) selector.value=previous;
    selector.dataset.options=signature;
  }
  const key=selector.value;
  const samples=history.map(p=>p.channels[key]).filter((p,i,a)=>p && p.sampled_at!==a[i-1]?.sampled_at);
  const unit=samples.at(-1).unit;
  const points=samples.filter(p=>p.unit===unit && frame.timestamp-p.sampled_at<=60);
  if(!points.length){panel.hidden=true;return;}
  const values=points.map(p=>p.value),min=Math.min(...values),max=Math.max(...values);
  const band=Math.max(row.kind==='printer'?2:unit==='deg'?1:.1,max-min);
  let path='',x,y;
  for(const [i,p] of points.entries()){
    x=Math.min(238,240-4*(frame.timestamp-p.sampled_at));
    y=15-24*(p.value-(min+max)*.5)/band;
    const gap=i===0 || p.sampled_at-points[i-1].sampled_at>(row.kind==='printer'?15:2.5);
    path+=(gap?'M':'L')+x.toFixed(1)+' '+y.toFixed(1)+(gap?'h.1':'');
  }
  panel.querySelector('path').setAttribute('d',path);
  const dot=panel.querySelector('circle');
  dot.setAttribute('cx',x);dot.setAttribute('cy',y);
  const decimals=unit==='°C'?0:2;
  const range=min===max?format(min,decimals):format(min,decimals)+' – '+format(max,decimals);
  text(panel.querySelector('b'),range+(unit==='deg'?'°':' '+unit));
}
export function mountPanel(box,close){
  const panel=node(box,'section');
  panel.className='instrument';
  panel.hidden=true;
  panel.setAttribute('aria-label','Station details');
  panel.innerHTML=`
    <header><strong></strong><button type="button" aria-label="Return to all stations" title="Return to all stations">×</button></header>
    <div class="signal"><i></i><b></b><time></time></div>
    <div class="readout"><span></span><strong></strong><div class="progress"><i></i></div></div>
    <div class="trace" hidden><div><select aria-label="Trend channel"></select><span>60 s</span><b></b></div>
      <svg viewBox="0 0 240 30" preserveAspectRatio="none" aria-hidden="true"><path/><circle r="2"/></svg></div>
    <div class="measures"></div>
    <div class="spatial"><span></span><div></div></div>
    <footer></footer>`;
  const get=s=>panel.querySelector(s);
  get('button').onclick=close;
  const values=get('.measures');
  const xyz=['X','Y','Z'].map(k=>{const p=node(get('.spatial div'),'span',k);return node(p,'b');});
  let signature;
  function update(row,frame,history,title){
    if(panel.dataset.stationId!==row.id) panel.scrollTop=0;
    panel.dataset.stationId=row.id;
    if(!panel.classList.contains(row.kind))panel.className='instrument '+row.kind;
    panel.classList.toggle('fresh',row.live);
    panel.classList.toggle('alert',['fault','stale','failed','invalid'].includes(row.state));
    text(get('header strong'),title);
    const archive=isArchive(frame.scope);
    text(get('.signal b'),join(row.state==='running'?'Printing':human(row.state),row.running && !archive?'Active cycle':''));
    text(get('time'),time(row.sampled_at));
    get('time').title='Last sample · local time';
    const [caption,value,pct]=hero(row,frame);
    text(get('.readout span'),caption);
    text(get('.readout strong'),value);
    get('.progress').hidden=!Number.isFinite(pct);
    if(Number.isFinite(pct)) get('.progress i').style.transform='scaleX('+Math.min(100,Math.max(0,pct))/100+')';
    trace(get('.trace'),row,history,frame);
    const groups=entries(row,frame),key=JSON.stringify(groups.map(([k,items])=>[k,items.map(([k])=>k)]));
    if(key!==signature){
      values.replaceChildren();
      for(const [name,items] of groups) {
        node(values,'h4',name);
        const table=node(values,'dl');
        if(name.endsWith('angles')) table.className='joints';
        for(const [name] of items){
          const pair=node(table,'div');
          node(pair,'dt',name);node(pair,'dd');
        }
      }
      signature=key;
    }
    const fields=values.querySelectorAll('dd');
    let i=0;
    for(const [,items] of groups) for(const [,value] of items) {
      const field=fields[i++];
      if(text(field,value))field.title=String(value);
    }
    text(get('.spatial > span'),(archive?'Current model':row.anchor.label)+' · World / mm');
    xyz.forEach((v,i)=>text(v,length(row.anchor.position_m[i])));
    text(get('footer'),human(row.owner)+' agent'+(archive?' · '+human(frame.scope):''));
  }
  return {panel,update};
}
