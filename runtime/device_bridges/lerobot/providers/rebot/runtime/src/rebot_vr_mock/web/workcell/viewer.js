import * as T from 'three';
import {createRobot} from './robot-view.mjs';
import {startLive} from './live-ui.mjs';
import {startGrippers} from './gripper-ui.mjs';
import {OrbitControls} from './vendor/OrbitControls.js';
import {RoomEnvironment} from './vendor/RoomEnvironment.js';
const $=id=>document.getElementById(id),canvas=$('scene');
const renderer=new T.WebGLRenderer({canvas,antialias:true,preserveDrawingBuffer:true});
renderer.setPixelRatio(Math.max(1,Math.min(devicePixelRatio,2)));renderer.outputColorSpace=T.SRGBColorSpace;
renderer.toneMapping=T.ACESFilmicToneMapping;renderer.toneMappingExposure=1.15;
const scene=new T.Scene();scene.background=new T.Color('#edf0ec');
const env=new RoomEnvironment(),pmrem=new T.PMREMGenerator(renderer);
scene.environment=pmrem.fromScene(env,.04).texture;env.dispose();pmrem.dispose();
const camera=new T.PerspectiveCamera(36,1,.01,30);camera.up.set(0,0,1);
const controls=new OrbitControls(camera,canvas);controls.enableDamping=true;
scene.add(new T.HemisphereLight(0xffffff,0x819282,2));
const light=new T.DirectionalLight(0xffffff,2);light.position.set(2,-3,4);scene.add(light);
function view(name){
 const positions={overall:[3.4,-4.8,2.8],side:[.3,-5.6,1.5],platen:[.55,-.85,.53]};
 camera.position.fromArray(positions[name]);controls.target.fromArray(name==='platen'?[-.29,0,.17]:[.06,0,-.2]);controls.update();
}view('overall');for(const id of ['overall','side','platen'])$(id).onclick=()=>view(id);
const cache=new Map();
async function stl(url){
 if(cache.has(url))return cache.get(url);
 const promise=(async()=>{const r=await fetch(url);if(!r.ok)throw Error(url);const b=await r.arrayBuffer(),v=new DataView(b),n=v.getUint32(80,true),p=new Float32Array(n*9),norm=new Float32Array(n*9);
 for(let i=0;i<n;i++){const o=84+i*50;for(let j=0;j<9;j++){p[i*9+j]=v.getFloat32(o+12+j*4,true);norm[i*9+j]=v.getFloat32(o+(j%3)*4,true);}}
 const g=new T.BufferGeometry();g.setAttribute('position',new T.BufferAttribute(p,3));g.setAttribute('normal',new T.BufferAttribute(norm,3));return g;})();cache.set(url,promise);return promise;
}
try{
 const [workcell,utm]=await Promise.all([fetch('workcell.json').then(r=>r.json()),fetch('utm.json.gz').then(r=>new Response(r.body.pipeThrough(new DecompressionStream('gzip'))).json())]);
 const robot=createRobot(T,scene,workcell.robot);
 await Promise.all(workcell.objects.map(async o=>{
 let geometry;if(o.kind==='box')geometry=new T.BoxGeometry(...o.size);else if(o.kind==='cylinder'){geometry=new T.CylinderGeometry(o.radius,o.radius,o.length,32);geometry.rotateX(Math.PI/2);}else geometry=await stl(o.url);
 const color=new T.Color().fromArray(o.color),m=new T.Mesh(geometry,new T.MeshStandardMaterial({color,metalness:o.name.includes('underframe')?.65:.18,roughness:.55}));m.name=o.name;
 m.applyMatrix4(new T.Matrix4().fromArray(o.transform));if(o.scale)m.scale.multiply(new T.Vector3(...o.scale));robot.links[o.link].add(m);
 }));
 const base=new T.Group();base.applyMatrix4(new T.Matrix4().fromArray(workcell.utm_base));scene.add(base);
 const groups={},textures={},loader=new T.TextureLoader();
 await Promise.all([...new Set(utm.parts.filter(p=>p.texture).map(p=>p.texture))].map(async path=>{const texture=await loader.loadAsync(path);texture.colorSpace=T.SRGBColorSpace;textures[path]=texture;}));
 for(const [name,tf]of Object.entries(utm.groups)){const group=new T.Group();group.position.fromArray(tf.translation);group.scale.fromArray(tf.scale);groups[name]=group;base.add(group);}
 for(const p of utm.parts){const g=new T.BufferGeometry();g.setAttribute('position',new T.Float32BufferAttribute(p.vertices,3));g.setIndex(p.indices);if(p.normals)g.setAttribute('normal',new T.Float32BufferAttribute(p.normals,3));else g.computeVertexNormals();if(p.uv)g.setAttribute('uv',new T.Float32BufferAttribute(p.uv,2));
 const m=new T.Mesh(g,new T.MeshStandardMaterial({color:p.color,metalness:p.metallic,roughness:p.roughness,side:T.DoubleSide,map:textures[p.texture]||null}));m.name=p.name;groups[p.group].add(m);}
 function gap(mm){const k=utm.kinematics,z=k.lower_surface_z+mm/1000,bottom=z+k.upper_stack,top=bottom+k.crosshead_thickness;groups.Crosshead.position.z=z;for(const side of ['Left','Right']){groups['BellowsLower'+side].position.z=k.deck_height;groups['BellowsLower'+side].scale.z=bottom-k.deck_height;groups['BellowsUpper'+side].position.z=top;groups['BellowsUpper'+side].scale.z=k.top_under-top;}$('readout').textContent=Number(mm.toFixed(2))+' mm';$('gap').value=mm;}
 $('gap').oninput=e=>gap(Number(e.target.value));gap(workcell.config.utm.gap_mm);$('status').textContent=`실제 MoveIt URDF ${workcell.objects.length}개 시각 형상 · QM100T ${utm.parts.length}개 부품 · 드래그로 회전 / 스크롤로 확대`;
 startLive({robot,home:workcell.robot.home,setGap:gap});
 await startGrippers({T,robot,canvas,camera,stl});
 window.workcellPreview={scene,groups,camera,controls,gap,robot};
}catch(e){$('status').textContent='로드 실패: '+e.message;console.error(e);}
function resize(){renderer.setSize(innerWidth,innerHeight,false);camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();}addEventListener('resize',resize);resize();
function frame(){controls.update();renderer.render(scene,camera);requestAnimationFrame(frame);}frame();
