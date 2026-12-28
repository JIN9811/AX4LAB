import * as T from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { createRobot } from "../../../../device_bridges/lerobot/providers/rebot/runtime/src/rebot_vr_mock/web/workcell/robot-view.mjs";

// The existing workcell articulation and the OMX viewer share a single Three.js bundle.
let cached;
// Virtual Lab's depth correction is needed only on long, sub-pixel CAD fillets.
function guardFilletDepth(shader) {
  shader.fragmentShader = "uniform mat4 projectionMatrix;\n" + shader.fragmentShader.replace(
    "#include <logdepthbuf_fragment>",
    `float reciprocalW = gl_FragCoord.w;
     float slope = max(fwidth(reciprocalW) - 0.01 * reciprocalW, 0.0);
     float ndcDepth = projectionMatrix[3].z * (reciprocalW - 0.5 * slope) - projectionMatrix[2].z;
     gl_FragDepth = clamp(0.5 * ndcDepth + 0.5, 0.0, 1.0);`
  );
}

async function createView() {
  const response = await fetch("/static/b601-live.bin.gz?v=2");
  if (!response.ok) throw new Error("B601 visual model unavailable");
  const bytes = new Uint8Array(await response.arrayBuffer());
  const buffer = bytes[0]===31 && bytes[1]===139
    ? await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer()
    : bytes.buffer;
  const offset = 4 + new DataView(buffer).getUint32(0,true);
  const model = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer,4,offset-4)));
  const attribute = (Type,[start,count],size,normalized=false) =>
    new T.BufferAttribute(new Type(buffer, offset+start, count),size,normalized);
  const scene = new T.Scene();
  const robot = createRobot({Group:T.Group,Vector3:T.Vector3,Matrix4:T.Matrix4}, scene, model.robot);
  const meshes = new Map();
  const corners = [];
  for (const part of model.parts) {
    let geometry = meshes.get(part.mesh);
    if (!geometry) {
      if (part.kind === "box") geometry = new T.BoxGeometry(...part.size);
      else {
        const data = model.meshes[part.mesh];
        geometry = new T.BufferGeometry();
        geometry.setAttribute("position",attribute(Float32Array,data.vertices,3));
        geometry.setAttribute("normal",attribute(Int16Array,data.normals,3,true));
        geometry.setIndex(attribute(data.uint16 ? Uint16Array : Uint32Array,data.faces,1));
        if (data.guard_count) {
          const split=geometry.index.count-data.guard_count;
          if (split) geometry.addGroup(0,split,0);
          geometry.addGroup(split,data.guard_count,1);
        }
        geometry.computeBoundingBox();
        geometry.computeBoundingSphere();
      }
      meshes.set(part.mesh,geometry);
    }
    const top = part.link === "table_top";
    const color = top ? new T.Color(0x775943) : new T.Color().fromArray(part.color);
    const material = new T.MeshStandardMaterial({
      color,metalness:top ? 0 : .25,roughness:top ? 1 : .53,side:T.DoubleSide,
    });
    let surface=material;
    if (geometry.groups.length && !top) {
      const fillet=material.clone();
      fillet.onBeforeCompile=guardFilletDepth;
      surface=[material,fillet];
    }
    const mesh = new T.Mesh(geometry,surface);
    if (part.transform) mesh.applyMatrix4(new T.Matrix4().fromArray(part.transform));
    if (part.scale) mesh.scale.multiply(new T.Vector3(...part.scale));
    robot.links[part.link].add(mesh);
    if (!top) {
      const {min,max} = geometry.boundingBox;
      for (const x of [min.x,max.x]) for (const y of [min.y,max.y]) for (const z of [min.z,max.z]) {
        corners.push({mesh, local:new T.Vector3(x,y,z), last:new T.Vector2()});
      }
    }
  }
  const sky = new T.HemisphereLight(0xeaf5ff,0x8596af,1.7);
  sky.position.set(0,0,1);
  const key = new T.DirectionalLight(0xfff3dc,2.1);
  key.position.set(2,1,3);
  const rim = new T.DirectionalLight(0xbadfff,1.7);
  rim.position.set(-2,-1,1);
  scene.add(sky,key,rim);
  const renderer = new T.WebGLRenderer({alpha:true,antialias:true});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1,1.6));
  const canvas = renderer.domElement;
  canvas.setAttribute("aria-label","B601 dual-arm model. Drag to orbit, scroll to zoom.");
  const camera = new T.PerspectiveCamera(32,1,.01,16);
  camera.up.set(0,0,1);
  const controls = new OrbitControls(camera,canvas);
  controls.minDistance=.16;
  controls.maxDistance=6;
  const sides = ["left","right"];
  let mounted, autoFit=true, frame=0;
  // Compare with the last *rendered* pose so small real movements accumulate.
  // Always apply telemetry, but skip rasterizing subpixel encoder jitter.
  const point = new T.Vector3();
  function projectedMotion(record=false) {
    const sx=canvas.width/2, sy=canvas.height/2;
    for (const {mesh,local,last} of corners) {
      point.copy(local).applyMatrix4(mesh.matrixWorld).project(camera);
      const x=point.x*sx, y=point.y*sy;
      if (record) last.set(x,y);
      else if (Math.hypot(x-last.x,y-last.y) >= .25) return true;
    }
    return false;
  }
  function draw() {
    if (frame || !mounted) return;
    frame = requestAnimationFrame(()=>{
      frame=0;
      if (mounted?.isConnected && !document.hidden) {
        renderer.render(scene,camera);
        projectedMotion(true);
      }
    });
  }
  controls.addEventListener("start",()=>{autoFit=false;});
  controls.addEventListener("change",draw);
  canvas.addEventListener("webglcontextrestored",draw);
  function fit() {
    autoFit=true;
    const bounds = new T.Box3();
    for (const side of sides) bounds.expandByObject(robot.links[side+"_base_link"]);
    bounds.getCenter(controls.target);
    const size = bounds.getSize(new T.Vector3());
    const height = Math.max(size.z + size.x*.36,(size.y+size.x*.3)/camera.aspect);
    const distance = Math.max(.48,height*.56 / Math.tan(camera.fov*Math.PI/360) + .5*size.x);
    // From the UTM side, positive world Y (the left arm) is screen left.
    camera.position.copy(controls.target).addScaledVector(new T.Vector3(-1,-.24,.38).normalize(),distance);
    controls.update();
    draw();
  }
  function resize() {
    if (!mounted) return;
    const w=mounted.clientWidth, h=mounted.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w,h,false);
    camera.aspect=w/h;
    camera.updateProjectionMatrix();
    if (autoFit) fit();
    else draw();
  }
  const observer = new ResizeObserver(resize);
  function pose(sample) {
    const values={};
    for(const side of sides) {
      const arm=sample?.[side];
      if (!arm) continue;
      for (let i=0;i<6;i++) values[side+"_joint"+(i+1)]=arm[i]*Math.PI/180;
      // The RS carriage has one drive. Both URDF prismatic joints follow it.
      if (Number.isFinite(arm[6])) for (const jaw of [1,2]) values[side+"_gripper_joint"+jaw]=arm[6]/1000;
    }
    robot.setPose(values);
    if (mounted && !frame && projectedMotion()) draw();
  }
  return {canvas,pose,fit,attach(el) {
    mounted=el;
    el.replaceChildren(canvas);
    observer.observe(el);
    resize();
  },detach(el) {
    if (mounted!==el) return;
    observer.disconnect();
    mounted=null;
    canvas.remove();
    cancelAnimationFrame(frame);
    frame=0;
  }};
}

export function mountB601(el,fitButton,signal) {
  let latest, viewer;
  if (!el) return;
  if (!cached) cached=createView().catch(error=>{cached=null; throw error;});
  cached.then(view=>{
    if (signal.aborted || !el.isConnected) return;
    viewer=view;
    view.pose(latest);
    view.attach(el);
    fitButton.addEventListener("click",view.fit,{signal});
    signal.addEventListener("abort",()=>view.detach(el),{once:true});
  }).catch(()=>{
    if (!signal.aborted) el.textContent="3D view unavailable. Joint measurements remain live.";
  });
  return row=>{latest=row;viewer?.pose(row);};
}
