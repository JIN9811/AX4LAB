// Embedded, read-only presentation of the same workcell and live pose feed.
// Adapted from MoldCell's HeadsUp overlay: project in world space and draw in CSS pixels.

import {Box3, Matrix4, Quaternion, Vector3} from 'three';
import {mountMission} from './hud_mission.js';
import {placeCallouts,visibilityMap} from './hud_layout.js';
import {isArchive,spatialFeed,spatialFrame} from './hud_data.js';
import {mountPanel,recordTrace,summary,text} from './hud_panel.js';

const views = {
  Orbit: [-.92,-2.3,3.95], Front: [0,-1,0.05], Side: [-1,0,0.05], Top: [0,-0.001,1],
};
const labels = {
  utm: 'UTM', left_arm: 'Left arm', right_arm: 'Right arm',
  printer_left: 'Printer L', printer_right: 'Printer R', scale: 'Scale',
};

const glyphs = {
  printer: 'M5 8V3h14v5M5 17H2V8h20v9h-3M5 13h14v8H5zM17 10.5h1',
  arm: 'M3 21h11M5 21l2-8-3-5 3-4 5 2 2 5 5 2m-1-5 3 2v5l-4 2M8 7h.1M7 13l6-3',
  scale: 'M3 19h18l-2-6H5zM12 13V8M3 5q9 6 18 0M10 16h4',
  utm: 'M4 21V3h16v18M2 21h20M4 9h16M12 9v4m-3 0h6M9 17h6m-3 0v4',
};
// Track physical components rather than the bounding box of a whole machine.
function trackedPart(id) {
  if (id.startsWith('printer')) return 'official_build_plate';
  if (id.endsWith('_arm')) return id.split('_')[0]+'_link6_0';
  return id==='utm' ? 'UpperPlaten' : 'CAS_08';
}

export function mountHud({camera, controls, ownBox, roots, layout, requestRender}) {
  const bar = document.createElement('nav');
  bar.className = 'lab-bar';
  bar.innerHTML = '<select aria-label="Camera view"></select><button>Fit</button><button aria-pressed="true">HUD</button><button title="Toggle full screen">Expand</button>';
  const preset = bar.querySelector('select');
  const station = document.createElement('select');
  station.setAttribute('aria-label','Focus station');
  station.add(new Option('All stations',''));
  bar.prepend(station);
  for (const name of Object.keys(views)) preset.add(new Option(name));
  const [fit, toggle, expand] = bar.querySelectorAll('button');
  const box = document.createElement('div');
  box.className = 'hud';
  box.innerHTML = '<svg class="leads" aria-hidden="true"></svg>';
  const caption = document.createElement('div');
  caption.className = 'lab-caption';
  document.body.append(box, bar, caption);
  const {panel,update:updatePanel}=mountPanel(box,()=>{frame(null);station.focus();});
  const mission=mountMission(box);
  const lower=roots.utm?.userData.visuals.find(m=>m.name==='LowerPlaten');
  const feed=spatialFeed();
  const rows = Object.entries(labels).filter(([id]) => layout().entities.some(e => e.id === id))
    .map(([id, name]) => {
      const tag = document.createElement('button');
      station.add(new Option(name,id));
      const kind=id.startsWith('printer')?'printer':id.endsWith('_arm')?'arm':id;
      tag.dataset.station=id;
      tag.className = 'anchor '+kind;
      tag.title = 'Focus ' + name;
      tag.innerHTML = `<b><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${glyphs[kind]}"/></svg>${name}<i></i></b>
        <span class="value"></span><span class="secondary"></span><span class="extra"></span><small hidden></small><span class="progress" hidden><i></i></span>`;
      tag.onclick = () => frame(id === focus ? null : id);
      box.append(tag);
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      line.classList.add(kind);
      line.innerHTML = '<path/><circle r="5"/><circle r="2.1"/><circle r="8" class="wave"/>';
      box.firstChild.append(line);
      const hover=on=>line.classList.toggle('hover',on);
      tag.onpointerenter=tag.onfocus=()=>hover(true);
      tag.onpointerleave=tag.onblur=()=>hover(false);
      const mesh=roots[id].userData.visuals.find(m=>m.name===trackedPart(id));
      const bounds=mesh?.geometry.boundingBox;
      const local=bounds?.getCenter(new Vector3());
      if(local && kind!=='arm') local.z=id==='utm'?bounds.min.z:bounds.max.z;
      return {id,tag,line,mesh,local,history:[],secondary:tag.querySelector('.secondary'),
              extra:tag.querySelector('.extra'),world:new Vector3(),anchor:new Vector3(),point:new Vector3(),
              value:tag.querySelector('.value'),note:tag.querySelector('small'),bar:tag.querySelector('.progress')};
    });
  let workbenchOrigin,motion=null,archived=false,sample=null,signals=null,tracking={},bedTime=0,context={};
  window.addEventListener('message',event=>{
    if (event.source!==parent || parent===window ||
        !/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(event.origin)) return;
    if(event.data?.type==='ax4lab.lab.motion'){
      if(archived)return;
      motion=event.data.packet;
    } else if(event.data?.type==='ax4lab.lab.telemetry'){
      if(archived || event.data.packet?.schema!=='ax4lab.lab-telemetry.v1')return;
      signals=event.data.packet;
    } else if(event.data?.type==='ax4lab.lab.hud'){
      context=event.data;
      workbenchOrigin=event.origin;
      archived=isArchive(context.scope);
      box.classList.toggle('archived',archived);
      if(archived) motion=signals=sample=null;
    } else return;
    present();
  });
  // The module awaits geometry. The iframe load event can precede mountHud.
  if (parent !== window) parent.postMessage({type:'ax4lab.lab.ready'},'*');
  const angles={
    utm:[-2.9,-.82,.77], scale:[-1.8,-.16,2.55],
    left_arm:[1.5,-2.4,1.8], right_arm:[1.5,2.4,1.8],
    printer_left:[-2.4,-.55,1.05], printer_right:[-2.4,-.55,1.05],
  };
  let focus = null, adjusted=false;
  controls.addEventListener('start',()=>{adjusted=true;});
  function refresh() {
    for (const row of rows) {
      const b = ownBox(row.id);
      b.getCenter(row.anchor);
      if (row.id.startsWith('printer')) row.anchor.z = b.min.z + b.getSize(new Vector3()).z*.52;
      if (row.id === 'scale') row.anchor.z = b.max.z;
    }
    caption.textContent = 'Layout r' + layout().revision + '   /   Bed b' + (layout().bed_revision ?? 0);
    present();
    requestRender();
  }
  const compact=()=>innerWidth<=620 && innerHeight>=390;
  function viewport(){
    let width=innerWidth,height=innerHeight,dx=0,dy=0;
    panel.hidden=!focus;
    const reserved=box.hidden?0:innerHeight-mission.shell.offsetTop;
    if(!box.hidden){height-=reserved+34;dy=reserved/2;}
    if(focus && !box.hidden) {
      if(compact()){
        dy+=panel.offsetHeight/2;
        height-=panel.offsetHeight+26;
      } else {
        dx=-(panel.offsetWidth+16)/2;
        width-=panel.offsetWidth+16;
        height-=8;
      }
    }
    if(!box.hidden){
      camera.setViewOffset(innerWidth,innerHeight,dx,dy-18,innerWidth,innerHeight);
    } else camera.clearViewOffset();
    return {width:Math.max(width,100),height:Math.max(height,90)};
  }
  function frame(id) {
    // Consume the previous orbit delta before placing the selected camera.
    const damping=controls.dampingFactor;
    controls.dampingFactor=1;
    controls.update();
    controls.dampingFactor=damping;
    adjusted=false;
    station.value=id || '';
    for(const row of rows) {
      row.tag.setAttribute('aria-pressed',String(id===row.id));
      if(id===row.id)row.side=0;
    }
    if (workbenchOrigin && focus !== id)
      parent.postMessage({type:'ax4lab.lab.focus', id},workbenchOrigin);
    focus = id;
    const space=viewport();
    const bounds = id ? ownBox(id) : layout().entities.reduce((b,e) => b.union(ownBox(e.id)), new Box3());
    const center = bounds.getCenter(new Vector3());
    const vector=preset.value==='Orbit' && id ? angles[id] : views[preset.value];
    // Maintain a useful horizontal field of view on portrait screens so
    // focusing on a printer does not put the camera behind the UTM.
    camera.zoom=compact() && id ? Math.min(1,camera.aspect*1.15) : 1;
    camera.updateProjectionMatrix();
    const direction = new Vector3(...vector).normalize();
    camera.position.copy(center).add(direction);
    camera.lookAt(center);
    const inverse = camera.quaternion.clone().invert();
    const tan = Math.tan(camera.fov*Math.PI/360)/camera.zoom;
    let distance = 0;
    for (const x of [bounds.min.x, bounds.max.x])
      for (const y of [bounds.min.y, bounds.max.y])
        for (const z of [bounds.min.z, bounds.max.z]) {
          const p = new Vector3(x,y,z).sub(center).applyQuaternion(inverse);
          distance = Math.max(distance, p.z + Math.max(Math.abs(p.x)*innerHeight/space.width,Math.abs(p.y)*innerHeight/space.height)/tan);
        }
    camera.position.copy(center).addScaledVector(direction, distance*1.08);
    controls.target.copy(center);
    controls.update();
    present();
    requestRender();
  }
  station.onchange=()=>frame(station.value || null);
  window.addEventListener('keydown',e=>{
    if(e.key==='Escape' && focus && !document.fullscreenElement) frame(null);
  });
  preset.onchange = () => frame(focus);
  fit.onclick = () => frame(null);
  toggle.onclick = () => {
    box.hidden = !box.hidden;
    toggle.setAttribute('aria-pressed', String(!box.hidden));
    if(adjusted)viewport();else frame(focus);
    requestRender();
  };
  expand.onclick = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch { expand.textContent='Unavailable'; }

  };
  document.addEventListener('fullscreenchange', () => {
    expand.textContent = document.fullscreenElement ? 'Exit' : 'Expand';
  });
  function worldAnchor(row){
    const {id,mesh,world,local}=row,root=roots[id],tcp=root.userData.tcp;
    let part=mesh?.name||id,orientation=root.getWorldQuaternion(new Quaternion());
    if(tcp) {
      const m=root.matrixWorld.clone().multiply(tcp);
      world.setFromMatrixPosition(m);
      orientation.setFromRotationMatrix(m).normalize();
      part=id.split('_')[0]+'_tcp';
    } else if(local) world.copy(local).applyMatrix4(mesh.matrixWorld);
    else world.copy(row.anchor);
    const label=tcp?'TCP':id==='scale'?'Pan':id==='utm'?'Upper platen':'Bed';
    return {part,label,position_m:world.toArray(),quaternion_xyzw:orientation.toArray(),tool:root.userData.gripperAsset};
  }
  function present(){
    const anchors=Object.fromEntries(rows.map(r=>[r.id,worldAnchor(r)]));
    if(anchors.utm && lower){
      const surface=lower.geometry.boundingBox, point=surface.getCenter(new Vector3());
      point.z=surface.max.z;
      anchors.utm.support_m=point.applyMatrix4(lower.matrixWorld).toArray();
    }
    const snapshot=spatialFrame({layout:layout(),anchors,sample,signals,motion,context,
      tracking:performance.now()-bedTime<6000?tracking:{}});
    mission.update(snapshot);
    feed.publish(snapshot);
    const active=new Set(snapshot.mission.agents.filter(a=>['running','printing','planning'].includes(a.status?.toLowerCase())).map(a=>a.station));
    for (const row of rows) {
      const {id,tag,line,note,bar}=row;
      const info=snapshot.stations[id],m=info.metrics;
      const [main,sub,extra]=summary(info,snapshot);
      text(row.value,main);
      text(row.secondary,sub);
      text(row.extra,extra);
      text(note,info.notes.join('\n'));
      note.hidden=!note.textContent;
      note.title=archived?'Cycle evidence':'Active cycle';
      const percent=m.cycle_progress?.value ?? (['running','printing','pause','paused'].includes(info.state)?m.progress?.value:null);
      bar.hidden=!Number.isFinite(percent);
      if(!bar.hidden) bar.firstChild.style.transform='scaleX('+Math.max(0,Math.min(1,percent/100))+')';
      const metric=info.kind==='arm' ? (info.live?info.anchor.position_m.map(n=>1000*n):[]) :
        info.kind==='printer'?[m.bed_z?.value]:m.gap?.source==='serial'?[m.gap.value]:[];
      if(metric.some((n,i)=>Math.abs(n-row.last?.[i])>(info.kind==='arm' ? .7 : .09)))row.until=performance.now()+900;
      row.last=metric;
      tag.classList.toggle('on',info.live);
      tag.classList.toggle('alert',['stale','failed','fault','invalid'].includes(info.state));
      for(const node of [tag,line]) {
        node.classList.toggle('moving',!!metric.length && performance.now()<row.until);
        node.classList.toggle('running',info.running || active.has(id));
        node.classList.toggle('highlight',info.highlight);
      }
      recordTrace(info,row.history,snapshot);
      if(focus===id)updatePanel(info,snapshot,row.history,labels[id]);
    }
    draw();
  }
  panel.querySelector('select').onchange=present;
  function update(data){
    if(archived)return;
    if(data) sample=data;
    present();
  }
  const view=new Matrix4(), clip=new Matrix4(), vector=new Vector3();
  let screen,size='',viewKey='';
  function silhouettes(w,h) {
    const next=w+'x'+h;
    if(next!==size){screen=visibilityMap(w,h);size=next;viewKey='';}
    view.multiplyMatrices(camera.projectionMatrix,camera.matrixWorldInverse);
    // Telemetry ticks and panel changes do not require re-projecting the CAD.
    const key=[...view.elements,layout().revision,layout().bed_revision,sample?.utm?.gap_mm,
      ...rows.map(r=>roots[r.id].userData.gripperAsset),...(sample?.joints?.positions||[])].join('/');
    if(viewKey===key)return;
    viewKey=key;
    screen.clear();
    rows.forEach((row,i)=>{
      for(const mesh of roots[row.id].userData.visuals){
        if(!mesh.visible || mesh.material.transparent || !mesh.geometry.boundingBox)continue;
        screen.paint(i+1,mesh.geometry.boundingBox,clip.multiplyMatrices(view,mesh.matrixWorld).elements);
      }
    });
  }
  function draw() {
    if(box.hidden)return;
    const w=box.clientWidth,h=box.clientHeight;
    if(!w||!h)return;
    silhouettes(w,h);
    const top=bar.offsetTop+bar.offsetHeight+7, bottom=mission.shell.offsetTop-7;
    const used=mission.draw(position=>{
      const p=vector.fromArray(position).project(camera);
      return {x:(1+p.x)*w/2,y:(1-p.y)*h/2,z:p.z};
    },focus,top,bottom);
    const points=[];
    for(const row of rows) {
      const p=row.point.copy(row.world).project(camera);
      const visible=(!focus || focus===row.id) && Math.max(Math.abs(p.x),Math.abs(p.y),Math.abs(p.z))<1;
      const mode=visible?(focus?'detail':'tag'):'none';
      if(row.mode!==mode){
        row.tag.style.visibility=mode==='tag'?'visible':'hidden';
        row.mode=mode;
        row.pin=null;
      }
      if(!visible){row.line.style.visibility='hidden';continue;}
      row.x=(1+p.x)*w/2;
      row.y=(1-p.y)*h/2;
      row.width=row.tag.offsetWidth;
      row.height=row.tag.offsetHeight;
      points.push(row);
    }
    const vertical=w<610 && bottom-top>390;
    const origin=row=>vertical?{vertical,side:row.side,x:row.left+row.width/2,y:row.cy+(row.side?-1:1)*row.height/2}
      :{side:row.side,x:row.side?row.left:row.left+row.width,y:row.cy};
    if(!focus)placeCallouts(points,w,top,bottom,vertical);
    for(const row of points) {
      const {line}=row;
      let from;
      if(focus){
        const end=panel.getBoundingClientRect();
        from=compact()?{x:end.left+end.width*.5,y:end.top,vertical:true}:
          {x:end.right,y:end.top+Math.min(end.height*.45,112)};
      } else from=origin(row);
      row.from=from;
      const pin=screen.pin(rows.indexOf(row)+1,from,row,used,row.pin);
      row.pin=pin;
      // An entirely occluded device remains selectable by its label.
      // Never place its point on the equipment standing in front of it.
      line.style.visibility=pin?'visible':'hidden';
      if(pin)used.push(pin);
    }
    // The visible edge can sort differently to the buried TCP or platen.
    if(!focus)placeCallouts(points,w,top,bottom,vertical);
    for(const row of points) {
      const {tag,line,left,cy,pin}=row;
      if(!focus)tag.style.transform='translate('+left.toFixed(1)+'px,'+cy.toFixed(1)+'px) translateY(-50%)';
      if(!pin)continue;
      line.firstChild.setAttribute('d',screen.leader(focus?row.from:origin(row),pin));
      mark(line,pin.x,pin.y);
    }
  }
  function mark(line,x,y){
    for(let i=1;i<line.children.length;i++){
      line.children[i].setAttribute('cx',x);
      line.children[i].setAttribute('cy',y);
    }
  }
  refresh();

  frame(null);
  return {draw,update,refresh,api:feed.api,beds:data=>{tracking=data;bedTime=performance.now();},
    refit:()=>{if(!adjusted)frame(focus);else viewport();}, archived:()=>archived,
    focus:id=>frame(Object.hasOwn(labels,id) ? id : null)};
}
