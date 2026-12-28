// Presentation of the same mission that spatial clients receive. Station
// assignments and tracked positions retain their distinct provenance.
const owners={bo:'Optimization',mtc:'MTC'};
const sources={mtc:'MTC',d555:'D555',ledger:'Event log',workflow:'Workflow',receipt:'Placement receipt',
  queue:'Print queue',orc:'ORC',schedule:'Scheduler',replay:'Replay'};
const names={printer_left:'Printer L',printer_right:'Printer R',left_arm:'Left gripper',right_arm:'Right gripper',
  scale:'Scale pan',utm:'UTM platen',table:'Table'};
const human=s=>String(s||'').replaceAll('_',' ').replace(/^./,x=>x.toUpperCase());
const join=(...parts)=>parts.filter(Boolean).join(' · ');
const agent=a=>owners[a?.agent] || human(a?.agent);
const position=s=>s.position_m?.map(v=>(v*1000).toFixed(1)).join(', ')+' mm';
const location=s=>s.state==='cleared'?'Fixture clear':s.state==='removing'?'Removal':
  s.state==='transfer'?'In transfer':names[s.station] || human(s.station);
const source=s=>s.state==='held'?'Grasp · TCP':sources[s.source] || human(s.source);
const extra=n=>n>1?' +'+(n-1):'';
function put(el,value) {
  if(el.textContent!==value){el.textContent=value;el.title=value;}
}
export function mountMission(box){
  const shell=document.createElement('section');
  shell.className='mission';
  shell.setAttribute('aria-label','Workcell activity');
  shell.innerHTML='<div class="mission-more" id="activity-list" hidden></div>'+
    '<button aria-controls="activity-list" aria-expanded="false">'+
    ['Agent','Specimen','Next task'].map(title=>'<span><small>'+title+'</small><b></b><em></em></span>').join('')+
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 10l5-5 5 5"/></svg></button>';
  const button=shell.querySelector('button'),more=shell.firstChild;
  const cards=Array.from(button.querySelectorAll('span'));
  const markers=document.createElement('div');
  markers.className='specimens';
  box.append(markers,shell);
  function toggle(){
    more.hidden=!more.hidden;
    button.setAttribute('aria-expanded',String(!more.hidden));
  }
  button.onclick=toggle;
  shell.onkeydown=e=>{if(e.key==='Escape' && !more.hidden){e.stopPropagation();toggle();}};
  let tracked=[],last='';
  function update(snapshot) {
    const m=snapshot.mission, current=m.agents[0], next=m.next;
    const playing=snapshot.scope==='replay', review=snapshot.scope==='recorded';
    const places=[...m.detected,...m.specimens];
    const assigned=m.specimens.find(s=>s.id && s.id===m.specimen_id);
    // A camera candidate on another surface does not identify this cycle's part.
    const matching=assigned && m.detected.find(d=>d.station===assigned.station);
    const specimen=matching || (assigned?.state==='transfer' && m.detected.find(d=>d.state==='held')) || assigned || places[0];
    const card=(i,title,value,note)=>{
      const [label,b,em]=cards[i].children;
      put(label,title);put(b,value);put(em,note);
    };
    card(0,join(playing?'Replay':review?'Recorded':'Agent',current?.status || m.phase),
      agent(current)?agent(current)+extra(m.agents.length):'Standby',
      current?.task || 'Awaiting experiment');
    card(1,join('Specimen',specimen?.source==='d555'?'D555':specimen?.source==='mtc'?'MTC':null),
      specimen?location(specimen)+extra(Math.max(m.detected.length,m.specimens.length)):
        m.tracking==='searching'?'No detection':m.specimen_id?'Location unknown':'No assignment',
      specimen?.position_m && specimen.reference!=='station'?position(specimen):
        specimen?join(human(specimen.state),specimen.ordinal?'#'+specimen.ordinal:specimen.id) :
        m.specimen_id || (m.tracking==='searching'?'D555 tracking':human(m.tracking)||'Waiting for data'));
    card(2,playing?'Next event':'Next task',next?agent(next):playing?'End of cycle':'Not scheduled',
      next?join(next.task,names[next.station]):playing?'Replay':review?'Recorded cycle':'Awaiting schedule');
    const lines=m.agents.map(a=>[agent(a),join(a.task,human(a.status),names[a.station],sources[a.source])]);
    if(m.specimen_id)lines.push(['Specimen ID',m.specimen_id]);
    for(const s of places)lines.push([source(s),join(location(s),human(s.state),s.ordinal?'#'+s.ordinal:null,
      s.id!==m.specimen_id?s.id:null,s.position_m?(s.reference==='station'?'Station ':'')+position(s):null)]);
    for(const a of next?.source==='schedule'?[next]:[next,m.pickup])if(a)
      lines.push([sources[a.source],join(agent(a),a.task,names[a.station])]);
    if(!lines.length)lines.push(['Tracking',m.tracking?human(m.tracking):'No current observation']);
    const key=JSON.stringify(lines);
    if(last!==key){
      last=key;
      more.replaceChildren(...lines.map(([label,value])=>{
        const row=document.createElement('div'), b=document.createElement('b'), t=document.createElement('span');
        b.textContent=label;t.textContent=value;row.append(b,t);return row;
      }));
    }
    tracked=places.filter(s=>s.position_m && (s.reference!=='station' ||
      !m.detected.some(d=>d.station===s.station) && !(m.detected.length && s.state==='transfer')));
    while(markers.childElementCount>tracked.length)markers.lastChild.remove();
    while(markers.childElementCount<tracked.length)markers.append(document.createElement('i'));
    tracked.forEach((s,i)=>{
      const dot=markers.children[i];
      dot.className=s.reference==='station'?'estimate':'observed';
      dot.setAttribute('aria-label',join('Specimen',location(s),source(s)));
      dot.setAttribute('role','img');
    });
  }
  function draw(project,focus,top,bottom) {
    const used=[];
    tracked.forEach((s,i)=>{
      const el=markers.children[i],{x,y,z}=project(s.position_m);
      el.hidden=!!((focus && s.station!==focus) || Math.abs(z)>1 || y<top || y>bottom || x<0 || x>innerWidth);
      if(!el.hidden){
        el.style.transform='translate('+x.toFixed(1)+'px,'+y.toFixed(1)+'px) translate(-50%,-50%) rotate(45deg)';
        used.push({x,y});
      }
    });
    return used;
  }
  return {shell,update,draw};
}
