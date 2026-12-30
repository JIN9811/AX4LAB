import {createPortal} from 'react-dom';
import {useEffect, useId, useState} from 'react';
import {Video, CircleDot, Scissors, Merge, ArrowDownToLine, RotateCcw, Trash2, SkipBack} from 'lucide-react';
import {request} from '../api';
import Modal from './Modal';
import {AutoReset,CollectionProgress,useAutoReset} from './AutoReset';
import NodeInstructions,{useNodeInstructions} from './NodeInstructions';
import {groupedInstructions,instructionChoices,suggestedInstruction} from '../skillInstructions';
import SkillTrajectory,{useEpisodes} from './SkillTrajectory';

const cameras={front:'Overhead · D555',left_wrist:'Left wrist · D405',right_wrist:'Right wrist · D405'};
const send=(command,fields={},signal)=>request('/skills',{method:'POST',body:{command,...fields},signal,target:'physical'});
const pending=['warming','armed','recording'];
const pretty=state=>state.charAt(0).toUpperCase()+state.slice(1);

function recordingHint(status,workspace){
 if(status.state==='warming')return status.start_from_home?'Synchronizing cameras and both arms…':
  'Buffering '+(status.pre_seconds||1)+' s from the selected cameras and both arms…';
 if(status.state==='recording')return 'Recording the active task. Stopping the recorder leaves robot motion unchanged.';
 if(status.start_from_home&&status.id)return status.message?'':'Waiting for HOME and the planned route.';
 if(workspace?.starting)return 'Cameras ready. Starting the selected robot task…';
 return workspace?'Ready to record the next run of this saved revision.':'Ready. Close this window and start the saved task. Recording ends with the run.';
}

export default function PhysicalSkills(props) {
 const url=globalThis.__REBOT_CONSOLE__?.skillsWorkspace;
 if(url&&!props.workspace){
  const link=new URL(url,location.href);
  if(props.revision){
   link.searchParams.set('skill_task',props.task.id);
   link.searchParams.set('skill_revision',props.revision);
  }
  return <button className="skills-toggle" title="Open MTC recording in Manipulation Bridge"
   onClick={()=>window.open(link.href,'_blank','noopener')}><Video size={15}/>MTC Recording</button>;
 }
 return <Recorder {...props}/>;
}

function Recorder({task,revision,dirty,physical,active,workspace}) {
 const [open,setOpen]=useState(false), [status,setStatus]=useState({state:'connecting'});
 const [error,setError]=useState(''),[busy,setBusy]=useState(false);
 const {state,slots=[],takes=[],instruction_presets:presets=[],datasets=[]}=status;
 const prompts=instructionChoices(status);
 const batch=status.collection;
 const running=!!batch?.active||pending.includes(state),shown=workspace?workspace.visible:open;
 const projectId=(batch?.active?batch.project_id:status.project_id)??workspace?.projectId;
 const progress=status.projects?.[projectId]??{};
 const saved=progress.saved??0;
 const oneClick=!!(workspace?.onArm&&status.auto_export);
 const folderTakes=projectId?takes.filter(t=>!t.project_id||t.project_id===projectId):takes;
 const hint=pending.includes(state)&&recordingHint(status,workspace);
 const refresh=workspace?shown:open||running||['finalizing','exporting'].includes(state);
 const notify=workspace?.onStatus;
 useEffect(()=>{notify?.(status);},[notify,status]);
 useEffect(()=>{
  if(busy||workspace&&!shown)return;
  const controller=new AbortController();
  let timer;
  async function poll(){
   let next;
   try{
    next=await request('/skills',{signal:controller.signal,target:'physical'});
   }catch(err){next={state:'offline',message:err.message};}
   if(controller.signal.aborted)return;
   setStatus(previous=>next.state==='offline'?{...previous,...next}:next);
   if(refresh)timer=setTimeout(poll,workspace&&next.state==='idle'&&!next.collection?.active?2500:850);
  }
  poll();
  return ()=>{clearTimeout(timer);controller.abort();};
 },[refresh,busy,!!workspace]);
 async function act(command,data,after){
  if(command==='stop')workspace?.clearRequest?.();
  setError('');setBusy(true);
  try{
   const dispatch=oneClick&&command==='arm';
   const res=await send(command,dispatch?{...data,auto_export:true}:data);
   if(dispatch)workspace.onArm(res);
   if(after)after(res);else setStatus(res);
  }catch(err){setError(err.message);}
  finally{setBusy(false);}
 }
 const content=<div className="physical-skills">
    <div className={workspace?'panel skill-record-panel':undefined}>
    <div className="skill-status">
     {workspace&&<h2>{task.name||'Select a saved task'}</h2>}
     <strong data-state={state}>{pretty(state)}</strong>
     {!workspace&&<span>{status.task_id||task.name}{status.revision?' · r'+status.revision:''}</span>}
     {status.frames!=null&&<span>{status.frames} frames</span>}
     {!batch?.active&&running&&<button disabled={busy} onClick={()=>act('stop')}>{state==='recording'?'Stop recording':'Disarm'}</button>}
    </div>
    {status.message&&<p role="status">{status.message}</p>}
    {error&&<p role="alert">{error}</p>}
    {workspace?.selection}
    {workspace&&<CollectionProgress batch={batch} act={act} busy={busy}/>}
    {running&&!batch?.active&&status.num_episodes&&<strong>Episode {status.retry_of?
     (folderTakes.find(t=>t.id===status.retry_of)?.episode_number??saved+1):saved+1} / {status.num_episodes}</strong>}
    {running?<div>
      {hint&&<p>{hint}</p>}
      {state==='armed'&&!status.id&&shown&&<Preview selected={status.cameras}/>}
      <div className="skill-tools">{Object.entries(status.source_age_ms||{}).map(([name,age])=><span key={name}>{cameras[name]} · {age} ms</span>)}</div>
    </div>:null}
    <div hidden={running}>
     <Setup catalog={workspace?.catalog} Picker={workspace?.Picker} key={task.id+':'+revision+':'+projectId} {...{task,revision,slots,takes,act,presets,prompts,projectId,progress,saved,oneClick}}
      episodeCount={workspace?.episodeCount} enabled={!active&&physical&&!dirty&&!!revision&&state==='idle'&&!busy}
      hint={workspace?.hint||(!physical?'Select the physical target to record.':dirty||!revision?'Save this task before recording.':active?'Wait for the current task to finish.':
       oneClick?'Runs the robot once and adds the episode to the project dataset.':'30 Hz · RGB-D and both arms · Arm first, then run the saved task.')}/>
    </div>
    {workspace?.controls}
    {workspace&&!running&&datasets.filter(d=>d.project_id===projectId).map(d=>
     <ProjectDataset key={d.repo_id} dataset={d} handoff={workspace.handoff}
      take={folderTakes.find(t=>t.dataset_id===d.repo_id)} act={act} idle={state==='idle'&&!busy}/>)}
    </div>
    <div className={workspace?'panel skill-review-panel':undefined}>
     <Review key={projectId} projectId={projectId} datasets={datasets} takes={folderTakes} prompts={prompts} act={act} enabled={!busy&&!batch?.active&&state==='idle'} visible={shown} handoff={workspace?.handoff}
      retryTask={!active&&physical&&!dirty&&revision?task.id:null} revision={revision} progress={progress} oneClick={oneClick}/>
    </div>
   </div>;
 if(workspace)return content;
 return <>
  <button className="skills-toggle" onClick={()=>{setOpen(true);setError('');}} aria-haspopup="dialog">
   {running?<CircleDot size={15}/>:<Video size={15}/>}Physical Skills{refresh&&state!=='idle'&&' · '+pretty(state)}
  </button>
  {open&&createPortal(<Modal title="Physical Skills" onClose={()=>setOpen(false)}>{content}</Modal>,document.body)}
 </>;
}

function Preview({selected=Object.keys(cameras)}){
 const [images,setImages]=useState({});
 useEffect(()=>{
  const ctrl=new AbortController();
  let timer;
  async function sample(){
   try{
    const data=await send('preview',{},ctrl.signal);
    if(!ctrl.signal.aborted&&data.images)setImages(data.images);
   }catch{ /* A missed thumbnail does not affect recording. */ }
   if(!ctrl.signal.aborted)timer=setTimeout(sample,1500);
  }
  sample();
  return ()=>{ctrl.abort();clearTimeout(timer);};
 },[]);
 return <div className="skill-views">{selected.map(key=><figure key={key}>
  <div>{images[key]&&<img alt={cameras[key]} src={images[key]}/>}</div><figcaption>{cameras[key]}</figcaption>
 </figure>)}</div>;
}

function TrainingInstruction({value,source,prompts,update,disabled=false,review=false,fromHome=false,groups}){
 const list=useId();
 const grouped=source==='grouped';
 const taskHint=fromHome?'The final empty return uses HOMEPOSE. All other training frames use the task instruction.':
  'Every training frame uses this instruction. Node labels stay in the annotations.';
 return <div className="skill-label-source">
  <label>LeRobot task<select disabled={disabled} value={source} onChange={e=>update({instruction_source:e.target.value})}>
   {groups&&<option value="grouped">Grouped skills</option>}
   <option value="task">{fromHome?'Task + HOMEPOSE':'One task instruction'}</option>
   <option value="segment">Per segment</option>
  </select></label>
  {grouped?<p className="skill-group-summary">{review?
   `${groups} skills. Edit the instruction ranges below. Node timing stays in the recording.`:
   'Each skill has one instruction for its entire range.'}</p>:
   <label>{review?'Episode instruction':'Task instruction'}<input value={value} maxLength={512} list={list}
    disabled={disabled} onChange={e=>update({instruction:e.target.value})}/></label>}
  <datalist id={list}>{prompts.map(text=><option key={text} value={text}/>)}</datalist>
  {grouped&&!review&&<div className="skill-groups" role="group" aria-label="Skill instructions">
   {Object.entries(groups).map(([key,text],i)=><label key={key}>
    <span>{String(i+1).padStart(2,'0')}</span>
    <input value={text} maxLength={512} list={list} aria-label={key==='axis_pick'?'Task instruction':key.replaceAll('_',' ')+' instruction'}
     onChange={e=>update(key==='axis_pick'?{instruction:e.target.value}:{group_instructions:{...groups,[key]:e.target.value}})}/>
   </label>)}
  </div>}
  {!grouped&&<p>{source==='task'?taskHint:
   'Each training frame uses its segment instruction. The episode instruction is metadata only.'}</p>}
 </div>;
}

function ProjectDataset({dataset,act,handoff,take,idle}){
 const train=dataset.split==='train';
 return <section className="skill-dataset">
  <div className="skill-heading">
   <div>
    <h3>{train?'Training dataset':'Holdout dataset'}</h3>
    <span>{dataset.total_episodes} {dataset.total_episodes===1?'episode':'episodes'} · {dataset.total_frames.toLocaleString('en-US')} frames · {dataset.cameras.map(c=>cameras[c]).join(' / ')}</span>
   </div>
   <div className="skill-tools">
    {dataset.ready?<><strong>{train?'Ready for training':'Ready for review'}</strong>
     <button onClick={()=>handoff('datasets',dataset)}>Open in Dataset Manage</button>
     {train&&<button onClick={()=>handoff('train',dataset)}>Use for training</button>}</>:
     idle&&take?<button onClick={()=>act('export',{id:take.id,label_revision:take.label_revision})}>Retry dataset save</button>:
      <span>Updating dataset…</span>}
   </div>
  </div>
 </section>;
}

function Setup({task,catalog,Picker,revision,slots,takes,act,enabled,hint,presets,prompts,projectId,progress,saved,episodeCount,oneClick}){
 const [seed,setSeed]=useState(''),[draft,setDraft]=useState({}),[specimen,setSpecimen]=useState(''),[print,setPrint]=useState('');
 const [selected,setSelected]=useState(Object.keys(cameras));
 const [pre,setPre]=useState(1);
 const goalKey='ax4lab.mtc.num_episodes.'+projectId;
 const [goal,setGoal]=useState(()=>{
  try{return localStorage.getItem(goalKey)||progress.num_episodes||episodeCount?.()||slots.length||10;}
  catch{return progress.num_episodes||slots.length||10;}
 });
 const validGoal=Number.isSafeInteger(Number(goal))&&Number(goal)>0;
 const nodes=useNodeInstructions(task,revision);
 const fromHome=nodes.items.some(({node})=>node.type==='MtcTransfer'&&node.params?.mtc?.start_from_home===true);
 const defaults=groupedInstructions(nodes.items,presets);
 const suggestion=suggestedInstruction(nodes.items,presets);
 const instruction=draft.instruction??defaults?.axis_pick??suggestion??task.name;
 const groups=defaults&&{...defaults,...draft.group_instructions,axis_pick:instruction};
 const source=draft.instruction_source??(groups?'grouped':suggestion?'task':'segment');
 const choices=slots.filter(s=>s.task_id===task.id),slot=choices.find(s=>s.seed_id===seed);
 const completed=new Set(takes.filter(t=>t.package).map(t=>t.metadata.seed_id).filter(Boolean));
 const auto=useAutoReset(task,projectId,catalog);
 const offerReset=oneClick&&Picker&&auto.available;
 const collecting=offerReset&&auto.enabled;
 const canArm=enabled&&selected.length>0&&validGoal;
 function arm(){
  act(collecting?'auto_start':'arm',{
   ...(collecting?{sequence:auto.sequence,reset_first:auto.first}:{}),
   ...(collecting&&auto.tableRecovery?{table_recovery:auto.tableRecovery}:{}),
   task_id:task.id,revision,seed_id:slot?.seed_id,split:slot?.split||(seed==='holdout'?'holdout':'train'),
   ...(projectId?{num_episodes:Number(goal),action:saved?'next':'start'}:{}),
   specimen_id:specimen,print_id:print,instruction,instruction_source:source,cameras:selected,
   ...(source==='grouped'?{group_instructions:groups}:{}),...(fromHome?{}:{pre_seconds:pre}),node_instructions:nodes.instructions()});
 }
 return <section>
  <div className="skill-heading"><h3>Record next run</h3>
   {projectId&&<div className="skill-progress">
    <progress value={saved} max={validGoal?Math.max(saved,Number(goal)):Math.max(saved,1)} aria-label="Folder progress"/>
    <span>{saved} / {validGoal?goal:'–'} saved in folder{validGoal&&saved>=goal?' · Target reached':''}</span>
   </div>}
   {choices.length>0&&<span>{completed.size} / {slots.length} seeds exported</span>}
  </div>
  <div className={projectId?'skill-form skill-episode-form':'skill-form'}>
   {projectId&&<label>Episode count<input type="number" min="1" step="1" value={goal} onChange={e=>{
    const count=e.target.value;setGoal(count);
    if(Number.isSafeInteger(+count)&&+count>0)try{localStorage.setItem(goalKey,count);}catch{/* Private browsing. */}
   }}/></label>}
   <label>Dataset<select value={seed} onChange={e=>setSeed(e.target.value)}>
    <option value="">Training · project dataset</option>
    {choices.map(s=><option key={s.seed_id} value={s.seed_id}>{s.seed_id} · {s.condition} · {s.split}{completed.has(s.seed_id)?' ✓':''}</option>)}
    <option value="holdout">Holdout · separate dataset</option>
   </select></label>
   <label>Specimen ID<input value={specimen} placeholder="Optional" onChange={e=>setSpecimen(e.target.value)}/></label>
   <label>Print ID<input value={print} placeholder="Optional" onChange={e=>setPrint(e.target.value)}/></label>
  </div>
  <TrainingInstruction value={instruction} source={source} prompts={prompts} fromHome={fromHome} groups={groups} update={patch=>setDraft({...draft,...patch})}/>
  {fromHome&&<p>After the D405 scan, the arm returns HOME while planning. Recording starts at HOME once the route is ready and ends on the final return to HOME.</p>}
  <div className="skill-capture">
   {!fromHome&&<label>Pre-roll<select value={pre} onChange={e=>setPre(Number(e.target.value))}>
    {[1,2,3].map(n=><option key={n} value={n}>{n} s before motion</option>)}
   </select></label>}
   <div role="group" aria-label="Recording cameras">
    {Object.entries(cameras).map(([key,name])=><label key={key}>
     <input type="checkbox" checked={selected.includes(key)} onChange={e=>setSelected(e.target.checked?[...selected,key]:selected.filter(c=>c!==key))}/>{name}
    </label>)}
   </div>
  </div>
  {source!=='grouped'&&<NodeInstructions {...nodes}/>}
  {offerReset&&<AutoReset config={auto} Picker={Picker}/>}
  <div className="skill-heading"><span>{collecting&&saved>=Number(goal)?'Increase the episode count to continue.':
   collecting&&canArm?'Runs physical tasks in order. The last specimen stays at the destination.':selected.length?hint:'Choose a recording camera.'}</span>
   <div className="skill-tools">
    {collecting?<button className="primary" disabled={!canArm||!auto.valid||saved>=Number(goal)} onClick={arm}>
     <CircleDot size={15}/>Start auto collection</button>:!oneClick?<button className="primary" disabled={!canArm} onClick={arm}><CircleDot size={15}/>Arm recording</button>:<>
     <button className={!saved?'primary':''} disabled={!canArm||saved>0} onClick={arm}><CircleDot size={15}/>Start recording</button>
     <button className={saved?'primary':''} disabled={!canArm||!saved} onClick={arm}
      title={saved?'Record episode '+(saved+1)+' with a new observation and plan.':'Save the first episode to continue.'}>Next episode →</button>
    </>}
   </div>
  </div>
 </section>;
}

function Review({projectId,takes:recent,datasets,prompts,act,enabled,visible,handoff,retryTask,revision,progress,oneClick}){
 const takes=useEpisodes(projectId,progress,recent,visible);
 const [playing,setPlaying]=useState(false);
 const [selection,setSelection]=useState(''), [take,setTake]=useState(null), [edited,setEdited]=useState(false);
 const [index,setIndex]=useState(0),[choice,setCamera]=useState('front'),[image,setImage]=useState(''),[error,setError]=useState('');
 const item=takes.find(t=>t.id===selection)||(edited?take:takes[0]),id=item?.id;
 const collection=datasets.find(d=>d.repo_id===item?.dataset_id);
 useEffect(()=>{if(!visible)setPlaying(false);},[visible]);
 useEffect(()=>{
  if(!id)return;
  const ctrl=new AbortController();
  setTake(null);setEdited(false);setIndex(0);setError('');setPlaying(false);setImage('');
  send('detail',{id},ctrl.signal).then(data=>{if(!ctrl.signal.aborted)setTake(data);}).catch(err=>{if(!ctrl.signal.aborted)setError(err.message);});
  return ()=>ctrl.abort();
 },[id]);
 // A reviewed export can finish while this episode is already selected.
 // Refresh its labels without rewinding the video or replacing local edits.
 useEffect(()=>{
  if(!id||edited||take?.id!==id||!(item?.label_revision>take.label_revision))return;
  const ctrl=new AbortController();
  send('detail',{id},ctrl.signal).then(data=>{
   if(!ctrl.signal.aborted)setTake(data);
  }).catch(err=>{if(!ctrl.signal.aborted)setError(err.message);});
  return ()=>ctrl.abort();
 },[id,item?.label_revision,take?.id,take?.label_revision,edited]);
 const available=item?.metadata?.cameras??Object.keys(cameras);
 const camera=available.includes(choice)?choice:available[0];
 const frames=item?.frames;
 useEffect(()=>{
  if(!visible||!id||!frames||index>=frames)return;
  const ctrl=new AbortController();
  let timer=setTimeout(async()=>{
   const started=performance.now();
   try{
    const data=await send('frame',{id,index,camera},ctrl.signal);
    if(ctrl.signal.aborted)return;
    setImage(data.image);
    if(!playing)return;
    if(index>=frames-1){setPlaying(false);return;}
    // At most ten preview requests per second, with one request in flight.
    timer=setTimeout(()=>setIndex(Math.min(frames-1,index+Math.max(1,Math.round((performance.now()-started)*item.fps/1000)))),
                     Math.max(0,100-(performance.now()-started)));
   }catch(err){if(!ctrl.signal.aborted){setError(err.message);setPlaying(false);}}
  },playing?0:60);
  return ()=>{clearTimeout(timer);ctrl.abort();};
 },[id,index,camera,frames,playing,item?.fps,visible]);
 const restore=progress.archived_id&&<button disabled={!enabled} onClick={()=>act('restore',{id:progress.archived_id})}><RotateCcw size={14}/>Undo delete</button>;
 if(!item)return <section><div className="skill-heading"><h3>Trajectories</h3><div className="skill-tools">
  {oneClick&&<><button disabled><SkipBack size={14}/>Rewind</button><button disabled><RotateCcw size={14}/>Retry episode ←</button>
   <button disabled><Trash2 size={14}/>Delete episode</button></>}{restore}
 </div></div><p>After a run, review the footage, adjust skill boundaries and save each instruction here.</p></section>;
 const grouped=take?.metadata.instruction_source==='grouped'&&!!take?.groups?.length;
 const segments=(grouped?take.groups:take?.segments)||[],selected=segments.findIndex(s=>s.start<=index&&index<s.end);
 const row=segments[selected],editable=enabled&&item.state==='review'&&!playing;
 function edit(patch){setSelection(id);setTake({...take,...patch});setEdited(true);}
 function modify(next){edit(grouped?{groups:next}:{segments:next});}
 function split(){
  modify(segments.flatMap((s,i)=>i===selected?[{...s,end:index},{...s,start:index,skill:'skill',instruction:''}]:[s]));
 }
 function merge(){
  modify(segments.flatMap((s,i)=>i===selected-1?[{...s,end:row.end}]:i===selected?[]:[s]));
 }
 const instructions=take?.node_instructions??{};
 function assign(path){
  if(!path)return;
  modify(segments.map((s,i)=>i===selected?{...s,node_path:path,timing:'manual',
   skill:path.split('/').at(-1),instruction:instructions[path]}:s));
 }
 const labels={id,label_revision:take?.label_revision};
 const bounds=take?.training_range??{start:0,end:frames};
 const source=take?.metadata.instruction_source??'segment';
 return <section>
  <div className="skill-heading"><h3>Trajectories</h3>
   <select aria-label="Recorded run" value={id} disabled={edited} onChange={e=>setSelection(e.target.value)}>
    {takes.map(t=><option key={t.id} value={t.id}>{t.episode_number?'#'+t.episode_number+' · ':''}{new Date(t.started_at).toLocaleString('en-GB')} · {t.task_id} · {t.metadata.seed_id||t.metadata.split} · {t.state}</option>)}
   </select>
  </div>
  {(error||item.error)&&<p role="alert">{error||item.error}</p>}
  {take?.id===id&&<>
   <TrainingInstruction review value={take.metadata.instruction||''} source={source} prompts={prompts} disabled={!editable} fromHome={take.metadata.start_from_home} groups={take.groups?.length}
    update={patch=>edit({metadata:{...take.metadata,...patch}})}/>
   <p>{item.profile.arm} · {frames} frames · {item.pre_frames} pre-roll · {Object.values(item.dropped||{}).reduce((a,b)=>a+b,0)} dropped · {item.metadata.split}</p>
   <div className="skill-tools">
    <button disabled={!enabled||edited||retryTask!==item.task_id||revision!==item.revision}
     title={oneClick?'Run the robot again with a fresh observation. A successful take replaces this episode.':'Arm the same saved task again.'}
     onClick={()=>act('arm',{...take.metadata,task_id:item.task_id,revision:item.revision,
      pre_seconds:take.metadata.pre_seconds||undefined,node_instructions:take.node_instructions,
      num_episodes:progress.num_episodes,action:'retry',id})}><RotateCcw size={14}/>Retry episode ←</button>
    <button disabled={!enabled||edited} onClick={()=>{setPlaying(false);setSelection('');act('archive',{id});}}>
     <Trash2 size={14}/>Delete episode</button>
    {restore}
    {oneClick&&retryTask===item.task_id&&<span>Retry runs the robot with a new plan.</span>}
   </div>
   {frames>0&&<div className="skill-review">
    <div className="skill-preview">
     <select aria-label="Review camera" value={camera} onChange={e=>setCamera(e.target.value)}>{available.map(key=><option key={key} value={key}>{cameras[key]}</option>)}</select>
     {image&&<img alt={'Frame '+index} src={image}/>}
     <input type="range" aria-label="Frame" min="0" max={frames-1} value={index} onChange={e=>{setPlaying(false);setIndex(+e.target.value);}}/>
     <div className="skill-heading">
      <button onClick={()=>{setPlaying(false);setIndex(0);}}><SkipBack size={14}/>Rewind</button>
      <button onClick={()=>{if(!playing&&index===frames-1)setIndex(0);setPlaying(!playing);}}>{playing?'Pause':'Play'}</button>
      <span>Frame {index}</span><span>{(index/item.fps).toFixed(2)} s</span>
     </div>
     <strong>Training range · {bounds.start}–{bounds.end-1} · {bounds.end-bounds.start} frames</strong>
     <div className="skill-tools">
      <button disabled={!editable||index>=bounds.end||index===bounds.start}
       onClick={()=>edit({training_range:{...bounds,start:index}})}>Start here</button>
      <button disabled={!editable||index<bounds.start||index+1===bounds.end}
       onClick={()=>edit({training_range:{...bounds,end:index+1}})}>End here</button>
      <button disabled={!editable||bounds.start===0&&bounds.end===frames}
       onClick={()=>edit({training_range:{start:0,end:frames}})}>Full take</button>
     </div>
     {!grouped&&row&&Object.keys(instructions).length>0&&<label>Node for selected frames
      <select disabled={!editable} value={row.node_path??''} onChange={e=>assign(e.target.value)}>
       <option value="" disabled>Assign a recorded node</option>
       {Object.entries(instructions).map(([path,name])=><option key={path} value={path}>{name} · {path}</option>)}
      </select>
     </label>}
     <div className="skill-tools">
      <button disabled={!editable||!row||index===row.start} onClick={split}><Scissors size={14}/>Split here</button>
      <button disabled={!editable||selected<1} onClick={merge} title="Keep the previous instruction"><Merge size={14}/>Merge back</button>
     </div>
    </div>
    <div className="skill-list">
     {segments.map((s,i)=><div className={grouped?'skill-row skill-group-row':'skill-row'} key={s.start} aria-current={i===selected}>
      {s.node_path&&<small title={s.timing} className="skill-node-key">{s.node_path}</small>}
      <button onClick={()=>{setPlaying(false);setIndex(s.start);}}>{s.start}–{s.end-1}</button>
      {(grouped?['instruction']:['skill','instruction']).map(key=><input key={key} value={s[key]} aria-label={key+' '+(i+1)} placeholder={key==='skill'?'Skill':'Enter task instruction'} maxLength={key==='skill'?64:512} disabled={!editable} onChange={e=>modify(segments.map((r,n)=>n===i?{...r,[key]:e.target.value}:r))}/>)}
     </div>)}
    </div>
   </div>}
   {frames>0&&<SkillTrajectory key={id} take={take} index={index} segments={segments} visible={visible}
    seek={n=>{setPlaying(false);setIndex(n);}}/>}
   <div className="skill-tools">
    <button disabled={!editable||(!edited&&!!take.label_revision)} onClick={()=>act('label',{...labels,segments:take.segments,groups:take.groups,instruction:take.metadata.instruction,
      instruction_source:source,training_range:bounds},res=>{setTake(res);setEdited(false);})}>Save instructions</button>
    <button className="primary" disabled={!editable||edited||!take.label_revision||!!item.package} onClick={()=>act('export',labels)}><ArrowDownToLine size={15}/>Export LeRobot</button>
   </div>
   {item.package&&<><code>{item.package}/lerobot</code>
    {handoff&&!edited&&take.label_revision===item.label_revision&&(!item.dataset_id||!progress.saved&&collection?.ready)&&<div className="skill-tools">
     <button onClick={()=>handoff('datasets',collection||item)}>Open in Dataset Manage</button>
     {item.metadata.split==='train'&&<button className="primary" onClick={()=>handoff('train',collection||item)}>Use for training</button>}
    </div>}</>}
  </>}
 </section>;
}
