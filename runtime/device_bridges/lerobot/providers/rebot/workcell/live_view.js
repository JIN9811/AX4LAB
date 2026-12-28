import * as T from 'three';
import {attachGrippers} from './gripper_view.js';
export async function attachLive({active=()=>!document.hidden,onSample,roots,scene,render,visuals,colliders,refresh}){
 const robot=await fetch('assets/robot-kinematics.json').then(r=>r.json());
 function fk(values){const out={world:new T.Matrix4()},todo=[...robot.joints];let loop=0;while(todo.length&&loop++<100){for(const j of [...todo]){if(!out[j.parent])continue;const m=new T.Matrix4().fromArray(j.transform),motion=new T.Matrix4(),v=values[j.name]??0;if(j.type==='revolute'||j.type==='continuous')motion.makeRotationAxis(new T.Vector3(...j.axis),v);if(j.type==='prismatic')motion.makeTranslation(...j.axis.map(x=>x*v));out[j.child]=out[j.parent].clone().multiply(m).multiply(motion);todo.splice(todo.indexOf(j),1);}}return out;}
 const home=fk(robot.home),kin=await fetch('assets/utm-kinematics.json').then(r=>r.json());let qSignature='',gapLast=null,current=home;
 // Fixed world registration is applied by the viewer. Keep TCP in base
 // coordinates so moving a station does not require another FK solve.
 function updateTcp(pose){
  for (const side of ['left','right']) {
   const root=roots[side+'_arm'],tcp=pose[side+'_tcp'];
   if(root && tcp) root.userData.tcp=home[side+'_base_link'].clone().invert().multiply(tcp);
  }
 }
 updateTcp(home);
 function robotPose(j){if(!j?.names||Date.now()/1000-j.timestamp>2)return false;const signature=JSON.stringify([j.names,j.positions]);if(signature===qSignature)return false;qSignature=signature;const values={...robot.home,...Object.fromEntries(j.names.map((n,i)=>[n,j.positions[i]]))},now=fk(values);
  current=now;updateTcp(now);
  for(const side of ['left','right']){const root=roots[side+'_arm'];if(!root)continue;const invBase=home[side+'_base_link'].clone().invert(),base=home[side+'_base_link'];for(const m of [...root.userData.visuals,...root.userData.colliders]){const link=m.userData.robotLink||m.name.replace(/_\d+$/,'');if(!home[link]||!now[link])continue;m.matrixAutoUpdate=false;m.matrix.copy(invBase).multiply(now[link]);if(!m.userData.jointLocal)m.matrix.multiply(home[link].clone().invert()).multiply(base);}}
  return true;
 }
 function utmPose(utm){if(!Number.isFinite(utm?.gap_mm)||utm.gap_mm===gapLast)return false;gapLast=utm.gap_mm;const root=roots.utm;if(!root)return;const gap=utm.gap_mm/1000,reference=kin.reference_gap_mm/1000;
  const oldBottom=kin.lower_surface_z+reference+kin.upper_stack,oldTop=oldBottom+kin.crosshead_thickness;
  const newBottom=kin.lower_surface_z+gap+kin.upper_stack,newTop=newBottom+kin.crosshead_thickness;
  for(const m of [...root.userData.visuals,...root.userData.colliders]){const g=m.userData.group;let s=1,z=0;if(g==='Crosshead')z=gap-reference;else if(g?.startsWith('BellowsLower')){s=(newBottom-kin.deck_height)/(oldBottom-kin.deck_height);z=kin.deck_height*(1-s);}else if(g?.startsWith('BellowsUpper')){s=(kin.top_under-newTop)/(kin.top_under-oldTop);z=newTop-s*oldTop;}m.position.z=z;m.scale.z=s;}
  return true;
 }
 let stopped=false,timer;
 async function tick(){
  if(stopped)return;
  try{
   if(!active())return;
   const response=await fetch('/api/live',{signal:AbortSignal.timeout(1800)});
   if(!response.ok){onSample?.(null);return;}
   const data=await response.json();
   if(!active())return;
   const robotChanged=robotPose(data.joints),utmChanged=utmPose(data.utm);
   if(robotChanged||utmChanged){scene.updateMatrixWorld(true);render();}
   onSample?.(data);
  }catch(e){
   onSample?.(null);
   console.warn('Live view: '+e.message);
  }finally{
   if(!stopped)timer=setTimeout(tick,document.hidden?5000:250);
  }
 }
 window.addEventListener('pagehide',()=>{stopped=true;clearTimeout(timer);},{once:true});
  if(utmPose({gap_mm:kin.calibrated_gap_mm})){scene.updateMatrixWorld(true);render();}
  await attachGrippers({active,roots,visuals,colliders,home,pose:()=>current,refresh});tick();
}
