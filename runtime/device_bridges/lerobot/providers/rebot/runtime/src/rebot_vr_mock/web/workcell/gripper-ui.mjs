/** The same persisted selection as the RViz interactive gripper menus. */
export async function startGrippers({T,robot,canvas,camera,stl}) {
 const state=await fetch('/api/grippers').then(r=>{if(!r.ok)throw Error('그리퍼 설정 읽기 실패');return r.json();});
 const groups={},pickable=[],menu=document.createElement('div');let current={...state.arms};
 menu.id='gripper-menu';menu.setAttribute('role','menu');menu.hidden=true;document.body.append(menu);
 const label=document.createElement('p');label.id='gripper-selection';label.className='hint';document.querySelector('aside').append(label);
 for(const arm of ['left','right']) {
  groups[arm]={};
  for(const kind of ['hard','soft']) {
   groups[arm][kind]=[];
   for(const jaw of ['left','right']) {
    const group=new T.Group();group.visible=false;robot.links[`${arm}_gripper_${jaw}`].add(group);groups[arm][kind].push(group);
    for(const part of state.catalog[kind][jaw]) {
     const mesh=new T.Mesh(await stl('robot/'+part.mesh),new T.MeshStandardMaterial({color:new T.Color().fromArray(part.color),roughness:.7}));
     mesh.userData.gripperArm=arm;group.add(mesh);pickable.push(mesh);
    }
   }
  }
 }
 function present(arms) {
  current={...arms};
  for(const arm of ['left','right'])for(const kind of ['hard','soft'])for(const group of groups[arm][kind])group.visible=arms[arm]===kind;
  label.textContent=`그리퍼 · 왼팔 ${arms.left} / 오른팔 ${arms.right} · 손가락 우클릭으로 변경`;
 }
 present(current);
 const ray=new T.Raycaster(),pointer=new T.Vector2();
 canvas.addEventListener('contextmenu',e=>{
  const rect=canvas.getBoundingClientRect();pointer.set((e.clientX-rect.left)/rect.width*2-1,-(e.clientY-rect.top)/rect.height*2+1);
  ray.setFromCamera(pointer,camera);
  const hit=ray.intersectObjects(pickable.filter(m=>m.parent.visible),false)[0];
  if(!hit){menu.hidden=true;return;}
  e.preventDefault();const arm=hit.object.userData.gripperArm;
  menu.replaceChildren();
  for(const kind of ['hard','soft']) {
   const button=document.createElement('button');button.type='button';button.setAttribute('role','menuitemradio');
   button.setAttribute('aria-checked',String(current[arm]===kind));button.textContent=(current[arm]===kind?'✓ ':'')+kind[0].toUpperCase()+kind.slice(1)+' gripper';
   button.onclick=async()=>{
    menu.querySelectorAll('button').forEach(b=>b.disabled=true);
    try {
     const r=await fetch('/api/grippers',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({arm,asset:kind})});
     if(!r.ok)throw Error('그리퍼 설정 저장 실패');present((await r.json()).arms);menu.hidden=true;
    }catch(error){label.textContent=error.message;menu.querySelectorAll('button').forEach(b=>b.disabled=false);}
   };menu.append(button);
  }
  menu.style.left=Math.max(0,Math.min(e.clientX,innerWidth-190))+'px';menu.style.top=Math.max(0,Math.min(e.clientY,innerHeight-100))+'px';menu.hidden=false;menu.querySelector('button').focus();
 });
 addEventListener('pointerdown',e=>{if(!menu.contains(e.target))menu.hidden=true;});
 addEventListener('keydown',e=>{if(e.key==='Escape')menu.hidden=true;});
 async function poll(){try{const r=await fetch('/api/grippers');if(r.ok)present((await r.json()).arms);}catch{}finally{setTimeout(poll,500);}}
 setTimeout(poll,500);
 return {groups};
}
