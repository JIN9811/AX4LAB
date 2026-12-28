import * as T from 'three';

// Geometry is shared by both arms; the cache is bounded by six catalog meshes.
export async function attachGrippers({active=()=>!document.hidden,roots,visuals,colliders,home,pose,refresh}) {
 const arms=['left','right'].filter(a=>roots[a+'_arm']?.userData.visuals.length);
 if(!arms.length)return;
 const cache=new Map(),owned={},current={};
 const surfaces=new Map();
 function surface(color){const key=color.join(',');if(!surfaces.has(key))surfaces.set(key,new T.MeshStandardMaterial({color:new T.Color().fromArray(color),roughness:.7,side:T.DoubleSide}));return surfaces.get(key);}
 const wire=new T.MeshBasicMaterial({color:0xb27843,wireframe:true,transparent:true,opacity:.25,depthWrite:false});
 let stopped=false,timer;
 async function mesh(url){
  if(cache.has(url))return cache.get(url);
  const r=await fetch(url);if(!r.ok)throw Error('Gripper asset: '+r.status);
  const b=await r.arrayBuffer(),v=new DataView(b),n=v.getUint32(80,true);
  if(b.byteLength!==84+n*50)throw Error('Invalid binary gripper STL');
  const p=new Float32Array(n*9),norm=new Float32Array(n*9);
  for(let i=0;i<n;i++)for(let j=0;j<3;j++)for(let k=0;k<3;k++){
   p[i*9+j*3+k]=v.getFloat32(84+i*50+12+j*12+k*4,true);
   norm[i*9+j*3+k]=v.getFloat32(84+i*50+k*4,true);
  }
  const g=new T.BufferGeometry();g.setAttribute('position',new T.BufferAttribute(p,3));g.setAttribute('normal',new T.BufferAttribute(norm,3));g.computeBoundingBox();cache.set(url,g);return g;
 }
 function remove(arm){for(const m of owned[arm]||[]){m.removeFromParent();for(const list of [visuals,colliders,roots[arm+'_arm'].userData.visuals,roots[arm+'_arm'].userData.colliders]){const i=list.indexOf(m);if(i>=0)list.splice(i,1);}}owned[arm]=[];}
 async function sync(){
  const r=await fetch('/api/grippers');if(!r.ok)throw Error('Gripper selection: '+r.status);const d=await r.json();let changed=false;
  for(const arm of arms){const kind=d.arms[arm];if(current[arm]===kind)continue;
   const loaded=[];for(const jaw of ['left','right'])for(const [i,p] of d.catalog[kind][jaw].entries())loaded.push({jaw,i,p,g:await mesh(p.url)});
   if(stopped)return;
   remove(arm);const root=roots[arm+'_arm'],inv=home[arm+'_base_link'].clone().invert();
   for(const {jaw,i,p,g} of loaded)for(const collision of [false,true]){
    const link=arm+'_gripper_'+jaw,m=new T.Mesh(g,collision?wire:surface(p.color));
    m.name=link+'_asset_'+i;m.userData={entity:arm+'_arm',robotLink:link,jointLocal:true,gripperAsset:kind};
    m.matrixAutoUpdate=false;m.matrix.copy(inv).multiply(pose()[link]);root.add(m);owned[arm].push(m);
    (collision?colliders:visuals).push(m);root.userData[collision?'colliders':'visuals'].push(m);
   }
   current[arm]=kind;root.userData.gripperAsset=kind;changed=true;
  }
  if(changed)refresh();
 }
 async function tick(){if(stopped)return;try{if(active())await sync();}catch(e){console.warn(e.message);}if(!stopped)timer=setTimeout(tick,document.hidden?10000:2000);}
 addEventListener('pagehide',()=>{stopped=true;clearTimeout(timer);for(const arm of arms)remove(arm);for(const g of cache.values())g.dispose();cache.clear();for(const m of surfaces.values())m.dispose();wire.dispose();},{once:true});
 await sync();timer=setTimeout(tick,2000);
}
