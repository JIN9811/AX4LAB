import * as T from 'three';
import {OrbitControls} from './vendor/OrbitControls.js';
import {RoomEnvironment} from './vendor/RoomEnvironment.js';
import {attachLive} from './live_view.js';
// Older scene owners and stored alignments can return Korean diagnostics.
function alignmentText(value) {
  if (!value) return value;
  return value.replaceAll('프린터 RGB-D 정합 후보가 하단 본체와 일치하지 않습니다', 'RGB-D alignment does not match the lower printer housing')
    .replaceAll('책상 높이 갱신', 'Desk height updated').replaceAll('베드 높이', 'Bed height')
    .replaceAll('위치', 'Position').replaceAll('베드', 'Bed');
}
const sceneNames = {bench:'Robot table',left_arm:'Left arm',right_arm:'Right arm',desk:'Desk · 1600',printer_left:'X2D · Left',printer_right:'X2D · Right',scale:'Scale · CAS',foamboard:'Foam board · 5 mm'};
function entityLabel(entity) {return sceneNames[entity.id] ?? entity.label;}
let modelId=new URLSearchParams(location.search).get('model');
const $=id=>document.getElementById(id),canvas=$('scene');
// An iframe hidden by a workspace tab can still have document.hidden === false.
let onScreen = true, animation;
const active = () => onScreen && !document.hidden;
const embedded = document.documentElement.dataset.hud === '1';
let hud;
if (embedded) {
 $('drag').checked=false;
 $('drag').disabled=true;
}
const renderer=new T.WebGLRenderer({canvas,antialias:true,preserveDrawingBuffer:true});renderer.setPixelRatio(Math.min(devicePixelRatio,1.6));renderer.outputColorSpace=T.SRGBColorSpace;renderer.toneMapping=T.ACESFilmicToneMapping;renderer.toneMappingExposure=.9;
const scene=new T.Scene();scene.background=new T.Color(getComputedStyle(document.documentElement).getPropertyValue('--ax-bg').trim() || '#f3f6fc');const camera=new T.PerspectiveCamera(38,1,.01,40);camera.up.set(0,0,1);
const controls=new OrbitControls(camera,canvas);controls.enableDamping=true;controls.minDistance=.15;controls.maxDistance=12;
const env=new RoomEnvironment(),pmrem=new T.PMREMGenerator(renderer);scene.environment=pmrem.fromScene(env,.04).texture;env.dispose();pmrem.dispose();
scene.add(new T.HemisphereLight(0xffffff,0x869b8d,.8));const light=new T.DirectionalLight(0xffffff,1.5);light.position.set(-2,-3,5);scene.add(light);
const grid=new T.GridHelper(5,50,0xb4c4b9,0xd8e0d9);grid.rotation.x=Math.PI/2;grid.position.set(.4,-.3,-.566);scene.add(grid);
if (embedded) {
 scene.background.set(0x0b1420);
 grid.material.transparent=true;
 grid.material.opacity=.14;
}
const revisionLabel = layout => `Layout r${layout.revision} · Bed b${layout.bed_revision ?? 0}`;
let positionBusy=false,positionTimer=null,bedReport={},layout,initial,saved,etag,selected='desk',dirty=true,unsaved=false,boxHelper;
const roots={},cache={},visuals=[],colliders=[],fields=['x','y','z','rx','ry','rz'];
for(let i=0;i<6;i++){const label=document.createElement('label');label.textContent=fields[i].toUpperCase();const input=document.createElement('input');input.id='coord-'+i;input.type='number';input.step=i<3?'1':'.1';input.min=i<3?'-10000':'-360';input.max=i<3?'10000':'360';label.append(input);$('coordinates').append(label);input.addEventListener('change',applyFields);}
function requestRender(){dirty=true;}controls.addEventListener('change',requestRender);
function setStatus(message){$('save-status').textContent=message;}
function changed(){unsaved=true;setStatus('Unsaved changes');dirty=true;updateSelection();}
function entity(){return layout.entities.find(e=>e.id===selected);}
function applyLayout(){for(const e of layout.entities){const g=roots[e.id];g.position.fromArray(e.xyz_mm.map(x=>x/1000));g.rotation.set(...e.rpy_deg.map(x=>x*Math.PI/180),'ZYX');for(const m of [...g.userData.visuals,...g.userData.colliders])if(m.userData.link==='bed_z')m.position.z=(260-(e.state?.bed_down_mm??260))/1000;}scene.updateMatrixWorld(true);updateSelection();dirty=true;}
function worldPose(e){const g=roots[e.id];g.updateWorldMatrix(true,false);const p=new T.Vector3(),q=new T.Quaternion(),s=new T.Vector3();g.matrixWorld.decompose(p,q,s);const a=new T.Euler().setFromQuaternion(q,'ZYX');return [...p.toArray().map(x=>x*1000),a.x*180/Math.PI,a.y*180/Math.PI,a.z*180/Math.PI];}
function setWorld(e,values){const g=roots[e.id],p=new T.Vector3(...values.slice(0,3).map(x=>x/1000)),q=new T.Quaternion().setFromEuler(new T.Euler(...values.slice(3).map(x=>x*Math.PI/180),'ZYX'));const m=new T.Matrix4().compose(p,q,new T.Vector3(1,1,1));if(e.parent)m.premultiply(roots[e.parent].matrixWorld.clone().invert());const lp=new T.Vector3(),lq=new T.Quaternion(),ls=new T.Vector3();m.decompose(lp,lq,ls);const a=new T.Euler().setFromQuaternion(lq,'ZYX');e.xyz_mm=lp.toArray().map(x=>x*1000);e.rpy_deg=[a.x,a.y,a.z].map(x=>x*180/Math.PI);applyLayout();changed();}
function applyFields(){const v=fields.map((_,i)=>Number($('coord-'+i).value));if(v.some((x,i)=>!Number.isFinite(x)||Math.abs(x)>(i<3?10000:360))){setStatus('Check coordinate limits.');return;}setWorld(entity(),v);}
function ownBox(id){const b=new T.Box3();for(const mesh of roots[id].userData.visuals){if(!mesh.geometry.boundingBox)mesh.geometry.computeBoundingBox();b.union(mesh.geometry.boundingBox.clone().applyMatrix4(mesh.matrixWorld));}return b;}
function updateSelection(){if(!layout)return;const e=entity();$('measure-selected').disabled=positionBusy||unsaved||!['printer','scale'].includes(e.asset);$('measure-all').disabled=positionBusy||unsaved;$('bed-controls').hidden=e.asset!=='printer';if(e.asset==='printer')$('bed-height').value=(342.2-(e.state?.bed_down_mm??260)).toFixed(2);const measured=bedReport.printers?.[e.id];$('bed-measurement').textContent=measured?(measured.accepted?`D555 samples ${measured.height_above_support_mm.toFixed(1)}mm · ${measured.valid_frames}samples · Std. dev. ${measured.frame_std_mm.toFixed(2)}mm`:`D555 height unchanged · ${(measured.issues||[]).join(' / ')}`):'';$('overlap').disabled=positionBusy||!!modelId&&modelId!=='desk';$('element').value=selected;const values=worldPose(e);values.forEach((x,i)=>{$('coord-'+i).value=Number(x.toFixed(i<3?2:3));});if(boxHelper){scene.remove(boxHelper);boxHelper.geometry.dispose();boxHelper.material.dispose();}if(embedded){display();return;}boxHelper=new T.Box3Helper(ownBox(selected),0x348063);scene.add(boxHelper);display();}
function display(){for(const e of layout.entities){const show=(!modelId||e.id===modelId)&&(!$('isolate').checked||e.id===selected);for(const m of roots[e.id].userData.visuals)m.visible=show;for(const m of roots[e.id].userData.colliders)m.visible=show&&$('collision').checked;}grid.visible=!$('isolate').checked;dirty=true;}
function markView(which) {
 for(const key of ['all','top','front','under']) $('view-'+key).setAttribute('aria-pressed',String(key===which));
}
controls.addEventListener('start',()=>markView(null));
function view(which){markView(which);const isolate=!!modelId||$('isolate').checked,b=isolate?ownBox(selected):new T.Box3(new T.Vector3(-.9,-1.15,-.565),new T.Vector3(1.35,.52,1.4));const center=b.getCenter(new T.Vector3()),size=b.getSize(new T.Vector3()),r=Math.max(...size.toArray());const directions={all:[-1.35,-1.7,1.1],top:[.001,0,2.7],front:[-2.4,-.4,.8],under:[1.2,-1.9,-1.2]};camera.position.copy(center).add(new T.Vector3(...directions[which]).multiplyScalar(r));controls.target.copy(center);controls.update();dirty=true;}
function geometry(raw,p) {
 const g=new T.BufferGeometry();
 const attribute=(descriptor,Type,size)=>new T.BufferAttribute(
   new Type(raw,descriptor.offset,descriptor.count),size);
 g.setAttribute('position',attribute(p.vertices,Float32Array,3));
 g.setIndex(attribute(p.faces,p.faces.uint16 ? Uint16Array : Uint32Array,1));
 if(p.normals) g.setAttribute('normal',attribute(p.normals,Float32Array,3));
 else g.computeVertexNormals();
 g.computeBoundingBox();
 return g;
}
// For very thin CAD fillets the depth slope can span the distance to
// another object within a pixel. Use reciprocal view depth and the far
// half of that footprint for steep slopes, leaving the geometry intact.
// Only marked opaque facets need explicit fragment depth.
function guardFilletDepth(shader) {
 shader.fragmentShader = 'uniform mat4 projectionMatrix;\n' + shader.fragmentShader.replace(
   '#include <logdepthbuf_fragment>',
   `float reciprocalW = gl_FragCoord.w;
    float slope = max(fwidth(reciprocalW) - 0.01 * reciprocalW, 0.0);
    float ndcDepth = projectionMatrix[3].z * (reciprocalW - 0.5 * slope) - projectionMatrix[2].z;
    gl_FragDepth = clamp(0.5 * ndcDepth + 0.5, 0.0, 1.0);`
 );
}
// The editor keeps the visual and collision data in the source file.
const DISPLAY_VERSION=3;

// Group the few grazing fillets in a second draw so the rest of the part
// keeps hardware depth testing, including coplanar labels and inlays.
function groupFillets(geometry, faces) {
 const source=geometry.index.array;
 const grouped=new source.constructor(source.length);
 let read=0, write=0, tail=source.length-3*faces.length;
 const split=tail;
 for(const face of faces) {
  const start=3*face;
  grouped.set(source.subarray(read,start),write);
  write+=start-read;
  grouped.set(source.subarray(start,start+3),tail);
  tail+=3;
  read=start+3;
 }
 grouped.set(source.subarray(read),write);
 geometry.setIndex(new T.BufferAttribute(grouped,1));
 if(split) geometry.addGroup(0,split,0);
 geometry.addGroup(split,source.length-split,1);
}
async function loadAsset(name, previewBytes) {
 const path = 'assets/' + (previewBytes ? `display/v${DISPLAY_VERSION}/` : '') + name;
 const [info, binary] = await Promise.all([fetch(path+'.json'), fetch(path+(previewBytes?'.bin.gz':'.bin'))]);
 if (!info.ok || !binary.ok) throw Error('Missing model '+name);
 if (previewBytes && Number(binary.headers.get('content-length'))!==previewBytes)
   throw Error('Outdated model '+name);
 const payload=previewBytes ? new Response(binary.body.pipeThrough(new DecompressionStream('gzip'))) : binary;
 const [meta, raw] = await Promise.all([info.json(),payload.arrayBuffer()]);
 if (previewBytes && raw.byteLength!==meta.raw_bytes) throw Error('Incomplete model '+name);
 const groups = {parts:[],collisions:[]};
 const surfaces = new Map(), guarded = new Map();
 for (const kind of embedded ? ['parts'] : ['parts','collisions']) for (const p of meta[kind]) {
  const key=JSON.stringify([kind,p.color,p.roughness,p.metallic,p.opacity,p.transmission,p.glass_color,p.ior,p.thickness_m]);
  let mat=surfaces.get(key);
  if (!mat) {
   if (kind==='collisions') mat=new T.MeshBasicMaterial({color:0xb27843,wireframe:true,transparent:true,opacity:.25,depthWrite:false});
   else if (p.transmission && !embedded) mat=new T.MeshPhysicalMaterial({color:p.glass_color,metalness:0,roughness:p.roughness,transmission:p.transmission,ior:p.ior,thickness:p.thickness_m,side:T.DoubleSide});
   else {
    const opacity=p.transmission ? (p.opacity ?? .16) : p.opacity??1;
    mat=new T.MeshStandardMaterial({color:p.transmission?p.glass_color:p.color,roughness:p.roughness,metalness:p.metallic,opacity,transparent:opacity<1,depthWrite:!embedded || !p.transmission,side:T.DoubleSide});
   }
   surfaces.set(key,mat);
  }
  const geo=geometry(raw,p);
  if(p.depth_guard?.length && !mat.transparent) {
   groupFillets(geo,p.depth_guard);
   if(!guarded.has(mat)) {
    const fillet=mat.clone();
    fillet.onBeforeCompile=guardFilletDepth;
    guarded.set(mat,[mat,fillet]);
   }
   mat=guarded.get(mat);
  }
  groups[kind].push({geometry:geo,mat,name:p.name,link:p.link,group:p.group});
 }
 return groups;
}
async function asset(name, manifest) {
 if (cache[name]) return cache[name];
 // Older caches collapsed thin walls and merged hard edges even when
 // their total surface area matched. Ignore them for every station.
 const entry=manifest[name];
 if (entry?.display_version===DISPLAY_VERSION && entry.display_bytes && typeof DecompressionStream==='function') {
  const bytes=entry.display_bytes;
  try { return cache[name]=await loadAsset(name,bytes); }
  catch { /* A partial local asset rebuild falls back to the original model. */ }
 }
 return cache[name]=await loadAsset(name);
}

try{
 const [state,init]=await Promise.all([fetch('/api/layout').then(r=>r.json()),fetch('/api/initial').then(r=>r.json())]);layout=state.layout;if(modelId&&!layout.entities.some(e=>e.id===modelId))modelId=null;saved=structuredClone(layout);initial=init;etag=state.etag;bedReport=await fetch('/api/bed-calibration').then(r=>r.ok?r.json():{});
 for(const e of layout.entities){const g=new T.Group();g.name=e.id;g.userData={visuals:[],colliders:[]};roots[e.id]=g;const o=new Option(entityLabel(e),e.id);$('element').add(o);}
 for(const e of layout.entities)(e.parent?roots[e.parent]:scene).add(roots[e.id]);
 // Shared resources: both printers use the same GPU geometry/material objects.
 const names=[...new Set(layout.entities.filter(e=>!modelId||e.id===modelId).map(e=>e.asset))];
 const manifest=embedded ? await fetch('assets/manifest.json').then(r=>r.json()).catch(()=>({})) : {};
 let loaded=0;
 async function createModel(name) {
  const a=await asset(name,manifest);
  for(const e of layout.entities.filter(e=>e.asset===name)) {
   for(const kind of ['parts','collisions']) for(const p of a[kind]){
    const m=new T.Mesh(p.geometry,p.mat);
    m.name=p.name;
    Object.assign(m.userData,{entity:e.id,link:p.link,group:p.group});
    roots[e.id].add(m);
    roots[e.id].userData[kind==='parts'?'visuals':'colliders'].push(m);
    (kind==='parts'?visuals:colliders).push(m);
   }
  }
  $('status').textContent='Loading workcell · '+(++loaded)+' / '+names.length;
 }
 if(embedded) await Promise.all(names.map(createModel));
 else for(const name of names) await createModel(name);
 if(modelId&&roots[modelId]){selected=modelId;$('isolate').checked=true;$('subtitle').textContent=entityLabel(layout.entities.find(e=>e.id===modelId));for(const option of $('element').options)option.disabled=option.value!==modelId;}
 const deskHeight=layout.entities.find(e=>e.id==='desk').top_mm ?? 748;
 $('desk-height').textContent=deskHeight;
 if(new URLSearchParams(location.search).get('asset')==='desk'){$('isolate').checked=true;$('subtitle').textContent=`Desk · 1600 × 600 × ${deskHeight} mm`;}
 applyLayout();
 if(embedded) {
   resize();
   const {mountHud}=await import('./assets/scene_hud.js');
   hud=mountHud({camera,controls,ownBox,roots,layout:()=>layout,requestRender});
 }
 await attachLive({active:()=>active()&&!hud?.archived(),onSample:hud?.update,roots,scene,render:requestRender,visuals,colliders,refresh:()=>{scene.updateMatrixWorld(true);updateSelection();requestRender();}});if(!embedded)view('all');setStatus(revisionLabel(layout));$('status').textContent='Drag to orbit · Scroll to zoom · Click to select';canvas.dataset.ready='true';
 window.workcell={hud:hud?.api,scene,roots,camera,controls,getLayout:()=>structuredClone(layout),select:id=>{selected=id;updateSelection();},worldPose:id=>worldPose(layout.entities.find(e=>e.id===id))};
}catch(e){if(embedded && parent!==window) parent.postMessage({type:'ax4lab.lab.failed'},'*');$('status').textContent='Could not load · '+e.message;console.error(e);}
$('element').onchange=e=>{selected=e.target.value;updateSelection();if($('isolate').checked)view('all');};
for(const key of ['all','top','front','under'])$('view-'+key).onclick=()=>view(key);
$('isolate').onchange=()=>{display();view('all');};$('collision').onchange=display;
$('reset-one').onclick=()=>{const e=entity(),base=initial.entities.find(x=>x.id===selected);e.xyz_mm=[...base.xyz_mm];e.rpy_deg=[...base.rpy_deg];applyLayout();changed();};
$('reload').onclick=async()=>{const r=await fetch('/api/layout');if(!r.ok){setStatus('Could not load');return;}const d=await r.json();layout=d.layout;saved=structuredClone(layout);etag=d.etag;unsaved=false;applyLayout();setStatus('Saved layout restored');};
$('save').onclick=async()=>{const b=$('save');b.disabled=true;setStatus('Saving…');try{const r=await fetch('/api/layout',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({layout,etag})});const d=await r.json();if(!r.ok)throw Error(d.error);layout=d.layout;saved=structuredClone(layout);etag=d.etag;unsaved=false;applyLayout();setStatus('Saved · '+revisionLabel(layout));showUpdate('SAVED',revisionLabel(layout)+' · Checking scene updates',4500);}catch(e){setStatus(e.message);}finally{b.disabled=false;}};
$('overlap').onclick=()=>{selected='desk';const e=entity();e.xyz_mm[0]=850;e.rpy_deg=[0,0,-90];applyLayout();changed();};
$('support').onclick=()=>{
 const e=entity(),p=worldPose(e),bottom=ownBox(selected).min.z;
 const desk=layout.entities.find(x=>x.id==='desk');
 let height=-.565;
 if(e.id==='desk')height=initial.entities.find(x=>x.id==='desk').xyz_mm[2]/1000;
 else if(e.asset==='foamboard'){
  const edge=new T.Vector3(0,0,((desk.top_mm ?? 748)-18)/1000).applyMatrix4(roots.desk.matrixWorld).z;
  height=edge-(ownBox(selected).max.z-bottom);
 }
 else if(e.parent==='bench')height=roots.bench.getWorldPosition(new T.Vector3()).z;
 else if(e.parent==='desk')height=new T.Vector3(0,0,((desk.top_mm ?? 748)+(desk.equipment_offset_mm ?? 0))/1000).applyMatrix4(roots.desk.matrixWorld).z;
 p[2]+=(height-bottom)*1000;setWorld(e,p);
};
const ray=new T.Raycaster(),mouse=new T.Vector2();let down,dragState;
function pointer(e){const b=canvas.getBoundingClientRect();mouse.set((e.clientX-b.left)/b.width*2-1,-(e.clientY-b.top)/b.height*2+1);ray.setFromCamera(mouse,camera);}
canvas.addEventListener('pointerdown',e=>{if(e.button!==0||!layout)return;down=[e.clientX,e.clientY];if(!$('drag').checked)return;pointer(e);const hit=ray.intersectObjects(visuals.filter(m=>m.visible),false).find(h=>h.object.userData.entity===selected);if(!hit)return;const world=worldPose(entity()),plane=new T.Plane(new T.Vector3(0,0,1),-hit.point.z),start=new T.Vector3();if(ray.ray.intersectPlane(plane,start)){dragState={plane,start,world};controls.enabled=false;canvas.setPointerCapture(e.pointerId);}});
canvas.addEventListener('pointermove',e=>{if(!dragState)return;pointer(e);const hit=new T.Vector3();if(ray.ray.intersectPlane(dragState.plane,hit)){const v=[...dragState.world];v[0]+=(hit.x-dragState.start.x)*1000;v[1]+=(hit.y-dragState.start.y)*1000;setWorld(entity(),v);}});
canvas.addEventListener('pointerup',e=>{if(dragState){dragState=null;controls.enabled=true;return;}if(!down||Math.hypot(e.clientX-down[0],e.clientY-down[1])>4||!layout)return;pointer(e);const h=ray.intersectObjects(visuals.filter(m=>m.visible),false)[0];if(hud){hud.focus(h?.object.userData.entity);return;}if(h){selected=h.object.userData.entity;updateSelection();}});
canvas.addEventListener('pointercancel',()=>{dragState=null;controls.enabled=true;});
addEventListener('beforeunload',e=>{if(unsaved){e.preventDefault();e.returnValue='';}});
function resize(){if(!innerWidth || !innerHeight)return;renderer.setSize(innerWidth,innerHeight,false);const previous=camera.aspect;camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();
 if(Math.abs(previous-camera.aspect)>.01)hud?.refit();
 dirty=true;}addEventListener('resize',resize);resize();
// Avoid queuing old poses behind an expensive frame. No synchronous GPU wait:
// station telemetry and input keep updating while rendering catches up.
const gl=renderer.getContext();
let lastFrame=0, pendingFrame=null;
function renderScene(){
 if(pendingFrame){
   if(gl.clientWaitSync(pendingFrame,0,0)===gl.TIMEOUT_EXPIRED)return;
   gl.deleteSync(pendingFrame);
   pendingFrame=null;
 }
 renderer.render(scene,camera);
 if(embedded && gl.fenceSync)pendingFrame=gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE,0);
 hud?.draw();
 dirty=false;
}
function loop(now=performance.now()) {
 if(!active())return;
 // Decay camera inertia in wall time. A fixed factor can keep a dense
 // workcell orbiting for dozens of frames on a software renderer.
 if(embedded) {
   const elapsed=now-lastFrame;
   controls.dampingFactor=elapsed>100 ? 1 : 1-Math.exp(-Math.max(8,elapsed)/55);
   lastFrame=now;
 }
 controls.update();
 if(dirty)renderScene();
 animation=requestAnimationFrame(loop);
}
function resume() {
 cancelAnimationFrame(animation);
 if(active()){resize();loop();}
}
new IntersectionObserver(([entry])=>{
 onScreen=entry.isIntersecting;
 resume();
}).observe(canvas);
document.addEventListener('visibilitychange',resume);
loop();

$('bed-height').onchange=()=>{const h=Number($('bed-height').value);if(!Number.isFinite(h)||h<82.2||h>342.2){setStatus('Bed range 82.2–342.2 mm');return;}entity().state={bed_down_mm:342.2-h};applyLayout();changed();};

const terminalPositions=new Set(['succeeded','partial','rejected','error','conflict','interrupted']);
function positionLock(value){positionBusy=value;if(!value)scanOutline([]);for(const id of ['save','reload','reset-one','support','overlap','bed-height','drag',...fields.map((_,i)=>'coord-'+i)])$(id).disabled=value;if(value)$('drag').checked=false;if(layout)updateSelection();}
async function pollPosition(id){
 try{const r=await fetch('/api/position-update/'+id);const d=await r.json();if(!r.ok)throw Error(d.error);const j=d.job;if(!terminalPositions.has(j.status))scanOutline(j.targets||[]);showUpdate(j.status==='capturing'?'CAPTURING':'REGISTERING',alignmentText(j.message));$('position-status').textContent=alignmentText(j.message)+(j.reasons?.length?' · '+j.reasons.map(alignmentText).join(' / '):'');
  if(terminalPositions.has(j.status)){clearTimeout(positionTimer);bedReport=await fetch('/api/bed-calibration').then(r=>r.ok?r.json():{});if(j.applied?.length&&!unsaved){$('position-status').textContent='Loading saved layout…';const state=await fetch('/api/layout').then(r=>r.json());const previous=layout;layout=state.layout;saved=structuredClone(layout);etag=state.etag;animateUpdate(previous,layout,j.applied);setStatus('D555 saved · '+revisionLabel(layout));}positionLock(false);updateSelection();showUpdate(j.applied?.length?'UPDATED':'UNCHANGED',alignmentText(j.message)+(j.applied?.length&&lastDelta?' · '+lastDelta:''),6000);$('position-status').textContent=alignmentText(j.message)+(j.reasons?.length?' · '+j.reasons.map(alignmentText).join(' / '):'');return;}
  positionLock(true);positionTimer=setTimeout(()=>pollPosition(id),1000);
 }catch(e){positionLock(false);$('position-status').textContent='Status unavailable · '+e.message;}
}
async function measurePosition(all){
 if(positionBusy||unsaved)return;positionLock(true);scanOutline(all?['printer_left','printer_right','scale']:[selected]);$('position-status').textContent='D555 Connecting…';
 try{const r=await fetch('/api/position-update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({targets:all?['printer_left','printer_right','scale']:[selected],etag})});const d=await r.json();if(!r.ok)throw Error(d.error);await pollPosition(d.job.id);}
 catch(e){positionLock(false);$('position-status').textContent=e.message;}
}
$('measure-selected').onclick=()=>measurePosition(false);$('measure-all').onclick=()=>measurePosition(true);
if(!embedded)fetch('/api/position-update').then(r=>r.json()).then(d=>{if(!d.job)return;if(!terminalPositions.has(d.job.status))pollPosition(d.job.id);else $('position-status').textContent=alignmentText(d.job.message)+(d.job.reasons?.length?' · '+d.job.reasons.map(alignmentText).join(' / '):'');}).catch(()=>{});

let hudTimer,transition=null,scanHelpers=[],lastDelta='';
function scanOutline(ids){for(const h of scanHelpers){scene.remove(h);h.geometry.dispose();h.material.dispose();}scanHelpers=[];for(const id of ids){if(!roots[id]||(modelId&&id!==modelId))continue;const h=new T.Box3Helper(ownBox(id),0x24c98d);h.material.transparent=true;h.material.opacity=.85;scene.add(h);scanHelpers.push(h);}dirty=true;}
const reduced=matchMedia('(prefers-reduced-motion: reduce)').matches;
function showUpdate(title,detail,ms=0){clearTimeout(hudTimer);$('update-hud').hidden=false;$('update-title').textContent=title;$('update-detail').textContent=detail;if(ms)hudTimer=setTimeout(()=>{$('update-hud').hidden=true;},ms);}
function animateUpdate(before,after,ids){
 const start=new Map(before.entities.map(e=>[e.id,e]));applyLayout();
 const delta=ids.map(id=>{const a=start.get(id),b=after.entities.find(e=>e.id===id);const dz=(a.state?.bed_down_mm??0)-(b.state?.bed_down_mm??0);return `${entityLabel(b)} ${Math.hypot(...b.xyz_mm.map((x,i)=>x-a.xyz_mm[i])).toFixed(1)}mm`+(Math.abs(dz)>.05?` · Bed Z ${dz>0?'+':''}${dz.toFixed(1)}mm`:'');});
 lastDelta=delta.join(' · ');showUpdate('REGISTERED',lastDelta,7000);
 if(reduced)return;
 const values=ids.map(id=>({id,from:roots[id].position.clone().fromArray(start.get(id).xyz_mm.map(x=>x/1000)),to:roots[id].position.clone(),q0:new T.Quaternion().setFromEuler(new T.Euler(...start.get(id).rpy_deg.map(x=>x*Math.PI/180),'ZYX')),q1:roots[id].quaternion.clone()}));
 const begin=performance.now();function frame(now){const p=Math.min(1,(now-begin)/1100),u=p*p*(3-2*p);for(const v of values){roots[v.id].position.lerpVectors(v.from,v.to,u);roots[v.id].quaternion.slerpQuaternions(v.q0,v.q1,u);}scene.updateMatrixWorld(true);dirty=true;if(p<1)requestAnimationFrame(frame);else updateSelection();}requestAnimationFrame(frame);
}
let statusTimer;
async function environmentStatus(){
 if(!active()){statusTimer=setTimeout(environmentStatus,2000);return;}
 try{const d=await fetch('/api/environments').then(r=>r.json());if(d.moveit?.state==='error'||d.isaac?.state==='error')$('connector-message').textContent=d.moveit?.message||d.isaac?.message||'';$('sync-status').replaceChildren();for(const [key,label] of [['moveit','MoveIt'],['isaac','Isaac']]){const item=d[key]||{},pill=document.createElement('span');pill.className='sync-pill';pill.dataset.state=item.state;pill.textContent=label+' · '+(item.connected?revisionLabel(item):item.state==='pending'?'Applying':item.state==='standby'?'Waiting':item.state==='starting'?'Starting':'Disconnected');pill.title=item.message||'';$('sync-status').append(pill);}}catch{}
 statusTimer=setTimeout(environmentStatus,document.hidden?10000:2000);
}
for(const [id,action] of [['connect-moveit','moveit-start'],['connect-isaac','isaac-start'],['stop-isaac','isaac-stop']])$(id).onclick=async()=>{const b=$(id);b.disabled=true;try{const r=await fetch('/api/connectors',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});const d=await r.json();$('connector-message').textContent=d.message||d.error;}catch(e){$('connector-message').textContent=e.message;}finally{b.disabled=false;}};
if (!embedded) environmentStatus();
else if (hud) {
 // Bed motion has its own revision. Never write layout edits from Live.
 let timer;
 async function syncLayout() {
   try {
     if (!active()) return;
     const response = await fetch('/api/scene');
     if (!response.ok) return;
     const next = await response.json();
     hud.beds(next.bed_tracking);
     if (next.revision === layout.revision && next.bed_revision === layout.bed_revision) return;
     // Keep layout metadata local to the layout API. The transform snapshot
     // may omit calibration fields, so never assume a new layout is calibrated.
     layout = {...layout,entities:next.entities,bed_revision:next.bed_revision,
       placement_calibrated:next.revision===layout.revision && layout.placement_calibrated,
       revision:next.revision};
     applyLayout();
     hud.refresh();
   } catch { /* Keep the last projected layout until the scene service is back. */ }
   finally {timer=setTimeout(syncLayout, 3000);}
 }
 timer=setTimeout(syncLayout,3000);
 addEventListener('pagehide',()=>clearTimeout(timer),{once:true});
}
