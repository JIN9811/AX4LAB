import {useEffect, useMemo, useState} from 'react';
import {request} from '../api';

function detail(fields,signal) {
 return request('/skills',{method:'POST',body:{command:'detail',...fields},target:'physical',signal});
}

// The status poll is deliberately bounded. Fetch older rows only when needed.
export function useEpisodes(project, progress, recent, visible) {
 const [archive,setArchive]=useState([]);
 const key=progress.saved;
 const truncated=key>recent.filter(row=>row.state==='review').length;
 useEffect(()=>{
  if(!project||!truncated||!visible){setArchive([]);return;}
  const ctrl=new AbortController();
  async function load(){
   const rows=[];
   while(!ctrl.signal.aborted){
    const page=await detail({view:'episodes',project_id:project,offset:rows.length},ctrl.signal);
    if(!page.episodes?.length)break;
    rows.push(...page.episodes);
    if(rows.length>=page.total)break;
   }
   if(!ctrl.signal.aborted)setArchive(rows);
  }
  load().catch(()=>{if(!ctrl.signal.aborted)setArchive([]);});
  return ()=>ctrl.abort();
 },[project,key,truncated,visible,progress.archived_id]);
 const ids=new Set(recent.map(t=>t.id));
 return [...recent,...archive.filter(t=>!ids.has(t.id))];
}

async function readTrace(id,arm,frames,signal){
 const values=new Float32Array(frames*14);
 for(let offset=0;offset<frames;){
  const page=await detail({view:'trajectory',id,arm,offset},signal);
  if(page.start!==offset||page.end<=offset||page.end>frames||page.arm!==arm||page.frames!==frames)
   throw new Error('Trajectory unavailable for this recording.');
  const bytes=Uint8Array.from(atob(page.f32le),c=>c.charCodeAt(0));
  if(bytes.length!==(page.end-offset)*14*4)throw new Error('Incomplete trajectory page.');
  const data=new DataView(bytes.buffer);
  for(let i=0;i<bytes.length/4;i++)values[offset*14+i]=data.getFloat32(i*4,true);
  offset=page.end;
 }
 return values;
}

function curves(samples,frames){
 const paths=[];
 for(let joint=0;joint<7;joint++){
  let min=Infinity,max=-Infinity;
  for(let i=joint;i<samples.length;i+=7){
   min=Math.min(min,samples[i]);
   max=Math.max(max,samples[i]);
  }
  const scale=20/Math.max(max-min,joint===6?.001:.04);
  const mid=(max+min)/2;
  for(const offset of [0,7]){
   let d='';
   for(let i=0;i<frames;i++){
    const y=joint*28+14-(samples[i*14+joint+offset]-mid)*scale;
    d+=(i?'L':'M')+i+' '+y.toFixed(2);
   }
   paths.push(<path key={joint+offset} d={d} vectorEffect="non-scaling-stroke"
    fill="none" className={offset?'trace-command':'trace-measured'}/>);
  }
 }
 return paths;
}

export default function SkillTrajectory({take,index,segments,seek,visible}){
 const {id,frames,fps}=take;
 const [arm,setArm]=useState(take.profile?.arm==='right'?'right':'left');
 const [samples,setSamples]=useState(null),[error,setError]=useState('');
 useEffect(()=>{
  if(!visible||!frames)return;
  const ctrl=new AbortController();
  setSamples(null);setError('');
  readTrace(id,arm,frames,ctrl.signal).then(data=>{if(!ctrl.signal.aborted)setSamples(data);})
   .catch(err=>{if(!ctrl.signal.aborted)setError(err.message);});
  return ()=>ctrl.abort();
 },[id,arm,frames,visible]);
 const paths=useMemo(()=>samples&&curves(samples,frames),[samples,frames]);
 const active=segments.find(r=>r.start<=index&&index<r.end);
 const last=Math.max(1,frames-1);
 function scrub(event){
  const rect=event.currentTarget.getBoundingClientRect();
  seek(Math.max(0,Math.min(last,Math.round((event.clientX-rect.left)*last/rect.width))));
 }
 return <div className="skill-trace">
  <div className="skill-heading">
   <h3>Joint trajectory</h3>
   <div className="skill-tools">
    <span className="trace-legend">Measured</span><span className="trace-legend trace-target">Command</span>
    <select value={arm} aria-label="Trajectory arm" onChange={e=>setArm(e.target.value)}>
     <option value="left">Left arm</option><option value="right">Right arm</option>
    </select>
   </div>
  </div>
  {error?<p role="status">{error}</p>:!samples?<p>Loading trajectory…</p>:<>
   {active&&<p className="trace-task">{active.instruction}</p>}
   <div className="trace-grid">
    <div>{['J1','J2','J3','J4','J5','J6','Finger'].map(k=><span key={k}>{k}</span>)}</div>
    <svg viewBox={`0 0 ${last} 196`} preserveAspectRatio="none" role="slider" tabIndex={0}
     aria-label="Trajectory frame" aria-valuenow={index} aria-valuemin={0} aria-valuemax={frames-1}
     onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);scrub(e);}}
     onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))scrub(e);}}
     onKeyDown={e=>{if(e.key==='ArrowRight'||e.key==='ArrowLeft'){
      e.preventDefault();seek(Math.min(last,Math.max(0,index+(e.key==='ArrowRight'?1:-1))));
     }}}>
     {active&&<rect x={active.start} y="0" width={active.end-active.start} height="196" fill="var(--ax-selected)"/>}
     {segments.slice(1).map(r=><line key={r.start} x1={r.start} x2={r.start} y2="196"
        stroke="var(--ax-muted)" strokeOpacity=".45" vectorEffect="non-scaling-stroke"/>)}
     {paths}
     <line x1={index} x2={index} y2="196" stroke="var(--ax-ink)" strokeWidth="1.5" vectorEffect="non-scaling-stroke"/>
    </svg>
    <div>{Array.from({length:7},(_,n)=>{
     const value=offset=>n===6?(samples[index*14+n+offset]*1000).toFixed(1)+' mm':
       (samples[index*14+n+offset]*180/Math.PI).toFixed(1)+'°';
     return <span key={n} title={'Target '+value(7)}>{value(0)}</span>;
    })}</div>
   </div>
   <div className="skill-heading"><span>0 s</span><span>Frame {index} · {(index/fps).toFixed(2)} s</span><span>{((frames-1)/fps).toFixed(2)} s</span></div>
  </>}
 </div>;
}
