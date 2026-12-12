import * as THREE from 'three';
import {OrbitControls} from './vendor/OrbitControls.js';
import {RoomEnvironment} from './vendor/RoomEnvironment.js';
const $=id=>document.getElementById(id);
let playing=false,elapsed=0,last=performance.now(),inspection=null;
async function init(){
 const revision=new URL(import.meta.url).searchParams.get('v')||'';
 const response=await fetch(`./scene.json?v=${encodeURIComponent(revision)}`,{cache:'no-store'});if(!response.ok)throw new Error('Model file unavailable');
 const data=await response.json(),params=data.parameters,pose={...params.default_pose};
 const configuration={door_installed:true};
 let dirty=true;
 const renderer=new THREE.WebGLRenderer({canvas:$('scene'),antialias:true,alpha:true,preserveDrawingBuffer:true});
 renderer.setPixelRatio(Math.min(devicePixelRatio,2));renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=.95;
 const scene=new THREE.Scene();const pmrem=new THREE.PMREMGenerator(renderer),env=new RoomEnvironment();scene.environment=pmrem.fromScene(env,.04).texture;scene.environmentIntensity=.6;env.dispose();pmrem.dispose();
 const camera=new THREE.PerspectiveCamera(36,1,.01,20);camera.up.set(0,0,1);
 const orbit=new OrbitControls(camera,$('scene'));orbit.enableDamping=true;orbit.minDistance=.12;orbit.maxDistance=4;orbit.maxPolarAngle=Math.PI*.53;
 orbit.addEventListener('change',()=>{dirty=true;});
 scene.add(new THREE.HemisphereLight(0xffffff,0x87978d,.7));
 const key=new THREE.DirectionalLight(0xffffff,1.8);key.position.set(1,-2,3);scene.add(key);
 const fill=new THREE.DirectionalLight(0xe2edff,.7);fill.position.set(-2,1,1.5);scene.add(fill);
 const grid=new THREE.GridHelper(2,40,0xb5c6bc,0xd9e2dc);grid.rotation.x=Math.PI/2;grid.position.z=-.002;scene.add(grid);
 const groups={},objects=[],colliders=[];
 for(const [name,c]of Object.entries(data.links)){const g=new THREE.Group();g.name=name;groups[name]=g;(c.parent?groups[c.parent]:scene).add(g);}
 function geometry(p){const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(p.vertices.flat(),3));g.setIndex(p.faces.flat());if(p.normals)g.setAttribute('normal',new THREE.Float32BufferAttribute(p.normals.flat(),3));else g.computeVertexNormals();return g;}
 for(const p of data.parts){
  const mat=p.transmission
   ?new THREE.MeshPhysicalMaterial({color:p.glass_color,metalness:0,roughness:p.roughness,transmission:p.transmission,ior:p.ior,thickness:p.thickness_m,side:THREE.DoubleSide})
   :new THREE.MeshStandardMaterial({color:p.color,metalness:p.metallic,roughness:p.roughness,opacity:p.opacity,transparent:p.opacity<1,depthWrite:p.opacity===1,side:THREE.DoubleSide});
  const mesh=new THREE.Mesh(geometry(p),mat);mesh.name=p.name;mesh.userData=p;groups[p.link].add(mesh);objects.push(mesh);
 }
 const collisionMaterial=new THREE.MeshBasicMaterial({color:0xc27c43,wireframe:true,transparent:true,opacity:.38,depthWrite:false});
 for(const c of data.collisions){const m=new THREE.Mesh(c.type==='box'?new THREE.BoxGeometry(...c.size):geometry(c),collisionMaterial);if(c.center)m.position.fromArray(c.center);m.userData=data.parts.find(p=>p.name===c.name);m.visible=false;groups[c.link].add(m);colliders.push(m);}
 const volume=new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(.256,.256,.260)),new THREE.LineBasicMaterial({color:0x378f72,transparent:true,opacity:.65}));
 volume.position.set(0,params.dimensions.bed_center_y_mm.value/1000,params.dimensions.main_nozzle_height_mm.value/1000-.130);volume.visible=false;scene.add(volume);
 const labels={head_x_mm:'Head X',head_y_mm:'Head Y',bed_down_mm:'Bed travel Z',door_deg:'Front door',ams_lid_deg:'AMS cover',nozzle_select_mm:'Switch nozzle cap'};
 for(const [k,label]of Object.entries(labels)){
  const [lo,hi]=params.limits[k],unit=k.endsWith('_deg')?'°':'mm';
  const div=document.createElement('div');div.innerHTML=`<div class="input-head"><label for="${k}">${label}</label><span class="number"><input id="${k}" type="number" min="${lo}" max="${hi}" step="0.1" value="${pose[k]}" aria-label="${label} value">${unit}</span></div><input id="${k}_slider" type="range" min="${lo}" max="${hi}" step="0.1" value="${pose[k]}" aria-label="${label} slider">`;
  $('jointControls').append(div);
  for(const suffix of ['', '_slider'])$(k+suffix).addEventListener('input',e=>{const v=Number(e.target.value);if(!Number.isFinite(v)||e.target.value==='')return;stop();pose[k]=Math.max(lo,Math.min(hi,v));applyPose(k+suffix);});
 }
 function applyPose(preserve=''){
  dirty=true;
  for(const [name,c]of Object.entries(data.links)){
   const g=groups[name];g.position.fromArray(c.origin);g.quaternion.identity();
   if(c.key){const q=pose[c.key]*(c.multiplier??1)*(c.type==='prismatic'?.001:Math.PI/180);if(c.type==='prismatic')g.position.addScaledVector(new THREE.Vector3(...c.axis),q);else g.quaternion.setFromAxisAngle(new THREE.Vector3(...c.axis),q);}
  }
  for(const m of [...objects,...colliders]){
   const p=m.userData;if(!p?.deform)continue;
   const a=m.geometry.attributes.position;
   for(let i=0;i<a.count;i++)a.setXYZ(i,...p.vertices[i].map((v,j)=>v+p.deform.dx[i][j]*(pose.head_x_mm-128)+p.deform.dy[i][j]*(pose.head_y_mm-128)));
   a.needsUpdate=true;m.geometry.computeBoundingSphere();
  }
  for(const k of Object.keys(labels))for(const s of ['', '_slider'])if(k+s!==preserve)$(k+s).value=pose[k].toFixed(1);
  const z=params.dimensions.main_nozzle_height_mm.value,cy=params.dimensions.bed_center_y_mm.value;
  $('readout').textContent=`Nozzle X ${(pose.head_x_mm-128).toFixed(1)} · Y ${(cy+pose.head_y_mm-128).toFixed(1)} · Z ${z.toFixed(1)}`;
  $('readout').appendChild(document.createElement('br'));$('readout').append(`Bed surface Z ${(z-pose.bed_down_mm).toFixed(1)}`);
  $('scene').dataset.pose=JSON.stringify(pose);scene.updateMatrixWorld(true);
 }
 function stop(){playing=false;$('play').textContent='Play motion';$('play').setAttribute('aria-pressed','false');}
 function display(){
  dirty=true;
  for(const m of objects){const p=m.userData;const exterior=(p.name.startsWith('g00_')||/^g0[12348]_/.test(p.name)||['fascia','enclosure'].includes(p.inspection_group));const ams=Number(p.name.slice(1,3))>=10||p.inspection_group==='ams';
   m.visible=(p.link!=='door'||configuration.door_installed)&&(!exterior||$('enclosure').checked)&&(!ams||$('ams').checked)
     &&(!inspection||(inspection==='head'?['toolhead_x','aux_hotend','nozzle_blocker'].includes(p.link):p.link==='bed_z'))
     &&($('headCover').checked||p.inspection_group!=='head_cover');
   m.material.emissive.set($('highlight').checked&&p.link!=='base'?0x145a43:0x000000);m.material.emissiveIntensity=.45;
  }
  colliders.forEach(m=>m.visible=(m.parent.name!=='door'||configuration.door_installed)&&$('collision').checked&&(!inspection||(inspection==='head'?['toolhead_x','aux_hotend','nozzle_blocker'].includes(m.parent.name):m.parent.name==='bed_z')));volume.visible=$('volume').checked&&!inspection;
  grid.visible=!inspection;
  $('scene').dataset.configuration=JSON.stringify(configuration);
  $('scene').dataset.visibleDoorParts=objects.filter(m=>m.userData.link==='door'&&m.visible).length;
  $('scene').dataset.visibleDoorColliders=colliders.filter(m=>m.parent.name==='door'&&m.visible).length;
  $('scene').dataset.visibleHinges=objects.filter(m=>m.userData.label.startsWith('Door hinge')&&m.visible).length;
 }
 $('doorRemoved').addEventListener('change',()=>{
  configuration.door_installed=!$('doorRemoved').checked;
  for(const suffix of ['','_slider'])$('door_deg'+suffix).disabled=!configuration.door_installed;
  display();
 });
 for(const k of ['enclosure','ams','volume','collision','highlight','headCover'])$(k).addEventListener('change',display);
 function view(name){
  inspection=name.startsWith('head-')?'head':name==='bed'?'bed':null;
  orbit.target.set(0,0,.34);
  if(name==='front')camera.position.set(0,-1.55,.36);
  else if(name==='rear')camera.position.set(0,1.55,.36);
  else if(name==='top')camera.position.set(.001,0,1.8);
  else if(name==='inside'){stop();pose.door_deg=105;applyPose();orbit.target.set(0,-.01,.32);camera.position.set(.48,-1.25,.43);}
  else if(name.startsWith('head-')){
   stop();scene.updateMatrixWorld(true);const p=groups.toolhead_x.getWorldPosition(new THREE.Vector3());
   orbit.target.copy(p).add(new THREE.Vector3(.010,0,.052));
   camera.position.copy(orbit.target).add(name==='head-front'?new THREE.Vector3(.10,-.28,.075):new THREE.Vector3(-.12,.29,.06));
  }
  else if(name==='bed'){
   stop();scene.updateMatrixWorld(true);orbit.target.copy(groups.bed_z.getWorldPosition(new THREE.Vector3()));
   camera.position.copy(orbit.target).add(new THREE.Vector3(.42,-.54,.40));
  }
  else camera.position.set(.95,-1.35,.95);
  display();
  camera.lookAt(orbit.target);orbit.update();$('scene').dataset.view=name;document.querySelectorAll('[data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===name));
 }
 document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>view(b.dataset.view)));
 $('play').addEventListener('click',()=>{playing=!playing;if(playing){elapsed=0;$('play').textContent='Pause';$('play').setAttribute('aria-pressed','true');}else stop();});
 $('reset').addEventListener('click',()=>{stop();Object.assign(pose,params.default_pose);applyPose();});
 $('savePose').addEventListener('click',()=>{const blob=new Blob([JSON.stringify({model:params.model,pose,configuration},null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='x2d-pose.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
 const viewport=$('scene').parentElement;function resize(){const w=viewport.clientWidth,h=viewport.clientHeight;renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();dirty=true;}new ResizeObserver(resize).observe(viewport);resize();applyPose();view('iso');
 $('loading').remove();$('status').textContent=`${data.parts.length} parts · 6 axes · Offline model`;
 // The dense static model does not need continuous redraws. This leaves the
 // UI/event loop available when collision wireframes or glass are displayed.
 function animate(now){const dt=Math.min(.1,(now-last)/1000);last=now;if(playing){elapsed+=dt;const t=elapsed*.5;Object.assign(pose,{head_x_mm:128+90*Math.sin(t),head_y_mm:128+90*Math.sin(t*.7),bed_down_mm:150+85*Math.sin(t*.4),door_deg:100,ams_lid_deg:40});applyPose();}orbit.update();if(dirty){renderer.render(scene,camera);dirty=false;}requestAnimationFrame(animate);}requestAnimationFrame(animate);
}
init().catch(e=>{$('loading').textContent=`Could not open model: ${e.message}`;console.error(e);});
