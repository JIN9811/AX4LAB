export class ApiError extends Error {
  constructor(message,status,details) { super(message); this.status=status; this.details=details; }
}
const consoleOptions = {...globalThis.__REBOT_CONSOLE__};
// The workspace loads the skills entry on demand, separately from the editor.
export function connectWorkspace(apiBase) {
  Object.assign(consoleOptions,{apiBase,managedSession:true});
  setExecutionTarget('physical');
}
let session;
let executionTarget=new URLSearchParams(globalThis.location?.search||'').get('target')==='isaac'?'isaac':'physical';
export const getExecutionTarget=()=>executionTarget;
export function setExecutionTarget(value){if(!['physical','isaac'].includes(value))throw new Error('Invalid execution target');executionTarget=value;}
export async function request(path,{method='GET',body,signal,contentType='application/json',target=executionTarget}={}) {
  const apiBase=consoleOptions.apiBase || '/api';
  const headers={Accept:'application/json','X-AX4LAB-Target':target};
  if(method!=='GET') {
    if (!consoleOptions.managedSession) {
    session ||= fetch(`${apiBase}/session`,{cache:'no-store'}).then(async response=>{if(!response.ok)throw new Error('세션을 가져오지 못했습니다.');return response.json();}).catch(error=>{session=null;throw error;});
    headers['X-Rebot-Token']=(await session).token;
    }
    headers['Content-Type']=contentType;
  }
  const payload=contentType==='application/json'?JSON.stringify(body):body;
  const response=await fetch(`${apiBase}${path}`,{method,headers,body:payload,cache:'no-store',signal:signal||AbortSignal.timeout(10000)});
  const data=await response.json().catch(()=>({error:'서버 응답을 읽을 수 없습니다.'}));
  if(!response.ok) { if(response.status===403)session=null; throw new ApiError(data.error||data.detail||`요청 오류 (${response.status})`,response.status,data.details); }
  return data;
}
export const api={
  recordingCatalog:signal=>request('/skills',{signal,target:'physical'}),
  vlaOptions:async signal=>{
    const options=await request('/vla/options',{signal});
    if(!consoleOptions.managedSession||options.state!=='offline')return options;
    // Authoring a task does not require starting the playback worker.
    const res=await fetch('/api/lerobot/remote-endpoints',{signal,cache:'no-store'});
    if(!res.ok)return options;
    const {endpoints={},managed=[]}=await res.json();
    return {...options,managed,targets:Object.fromEntries(Object.entries(endpoints).map(([id,item])=>[id,item.name]))};
  },
  instruction:(id,body)=>request(`/runs/${encodeURIComponent(id)}/instruction`,{method:'POST',body}),
  graspStls:()=>request('/grasp/stls'),
  resetSpecimen:target=>request('/grasp/specimen/reset',{method:'POST',target,body:{},signal:AbortSignal.timeout(20000)}),
  uploadGraspStl:(file,scale)=>request(`/grasp/stls?${new URLSearchParams({name:file.name,scale_to_m:String(scale)})}`,{
    method:'POST',body:file,contentType:'model/stl',signal:AbortSignal.timeout(315000),
  }),
  applyGraspStl:id=>request(`/grasp/stls/${encodeURIComponent(id)}/apply`,{method:'POST',body:{},signal:AbortSignal.timeout(315000)}),
  deleteGraspStl:id=>request(`/grasp/stls/${encodeURIComponent(id)}`,{method:'DELETE'}),
  graspModelStatus:()=>request('/grasp/models/status'),
  cameraStatus:signal=>request('/grasp/cameras',{signal}),
  configureCamera:(id,mode)=>request(`/grasp/cameras/${encodeURIComponent(id)}`,{method:'PATCH',body:{mode}}),
  changeGraspModel:(operation,name)=>request(`/grasp/models/${name?encodeURIComponent(name)+'/':''}${operation}`,{
    method:'POST',body:{},signal:AbortSignal.timeout(315000),
  }),
  selectGraspBackend:backend=>request('/grasp/models/backend',{method:'POST',body:{backend},signal:AbortSignal.timeout(315000)}),
  connector:()=>request('/connector'),teachingStatus:()=>request('/teaching/status'),
  capturePose:body=>request('/teaching/pose',{method:'POST',body}),
  recordTrajectory:body=>request('/teaching/trajectory',{method:'POST',body}),
  status:target=>request('/status',{target}),catalog:()=>request('/catalog'),states:()=>request('/states'),trajectories:()=>request('/trajectories'),tasks:()=>request('/tasks?archived=all'),
  transferGraph:signal=>request('/mtc/transfer-graph',{signal}),
  transferStatus:signal=>request('/mtc/status',{signal}),
  reconnectTarget:target=>request('/target/reconnect',{method:'POST',body:{},target,signal:AbortSignal.timeout(315000)}),
  reconnectMtc:()=>request('/mtc/reconnect',{method:'POST',body:{},signal:AbortSignal.timeout(20000)}),
  mtcRecovery:()=>request('/mtc/recovery'),
  recoverMtc:()=>request('/mtc/recover',{method:'POST',body:{},signal:AbortSignal.timeout(60000)}),
  task:id=>request(`/tasks/${encodeURIComponent(id)}`),
  editProjects:body=>request('/tasks/projects',{method:'POST',body}),
  save:(task,revision,project_id)=>request(`/tasks/${encodeURIComponent(task.id)}`,{method:'PUT',body:{task,revision,project_id}}),
  archive:(id,revision)=>request(`/tasks/${encodeURIComponent(id)}/archive`,{method:'POST',body:{revision}}),
  restore:(id,revision)=>request(`/tasks/${encodeURIComponent(id)}/restore`,{method:'POST',body:{revision}}),
  remove:(id,revision)=>request(`/tasks/${encodeURIComponent(id)}?revision=${revision}`,{method:'DELETE'}),
  validate:(task,{draft=false}={})=>request('/validate',{method:'POST',body:draft?{task,draft:true}:{task}}),
  import:(format,content)=>request('/import',{method:'POST',body:{format,content}}),
  runs:()=>request('/runs'),run:id=>request(`/runs/${encodeURIComponent(id)}`),
  start:(task_id,revision,mode,target,empty_pick,call_revisions)=>request('/runs',{method:'POST',body:{task_id,revision,mode,empty_pick,call_revisions},target,signal:AbortSignal.timeout(20000)}),
  pause:id=>request(`/runs/${encodeURIComponent(id)}/pause`,{method:'POST',body:{}}),
  resume:id=>request(`/runs/${encodeURIComponent(id)}/resume`,{method:'POST',body:{}}),
  cancel:id=>request(`/runs/${encodeURIComponent(id)}/cancel`,{method:'POST',body:{}}),
};
