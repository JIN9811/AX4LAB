/** Articulation follows the URDF joint origin, then motion in joint coordinates. */
export function createRobot(T, scene, model) {
  const links=Object.fromEntries(model.links.map(n=>{const g=new T.Group();g.name=n;return [n,g];}));
  const motions={};
  scene.add(links.world);
  for(const joint of model.joints) {
    const origin=new T.Group();origin.name=joint.name+'_origin';
    origin.applyMatrix4(new T.Matrix4().fromArray(joint.transform));
    const motion=new T.Group();motion.name=joint.name+'_motion';
    origin.add(motion);motion.add(links[joint.child]);links[joint.parent].add(origin);
    if(joint.type!=='fixed') motions[joint.name]={node:motion,type:joint.type,axis:new T.Vector3(...joint.axis).normalize()};
  }
  let current={...model.home};
  function setPose(values) {
    current={...model.home,...values};
    for(const [name,m] of Object.entries(motions)) {
      const q=Number.isFinite(current[name])?current[name]:model.home[name];
      if(m.type==='prismatic') m.node.position.copy(m.axis).multiplyScalar(q);
      else m.node.quaternion.setFromAxisAngle(m.axis,q);
    }
    links.world.updateMatrixWorld(true);
  }
  setPose(model.home);
  return {links,setPose,getPose:()=>({...current})};
}
