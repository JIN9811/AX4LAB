"""Physics overlay; never changes the source workcell or hardware parameters."""
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from rebot_paths import resolve_paths
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
LAB = Path(os.environ.get('AX4LAB_SCENE_ASSETS',resolve_paths().workcell_root))
STATE = ROOT / '.runtime/isaac-execution'
DOMAIN = 75


def model_contract():
    model = ET.parse(LAB / 'exports/isaac/robot.urdf')
    joints = {j.get('name'): j for j in model.findall('./joint') if j.get('type') in ('revolute', 'prismatic')}
    limits = {n: (float(j.find('limit').get('lower')), float(j.find('limit').get('upper'))) for n, j in joints.items()}
    home = {n: 0. for n in joints}
    semantic = ET.parse(LAB / 'exports/workcell.srdf')
    for group in semantic.findall("./group_state[@name='home']"):
        home.update({j.get('name'): float(j.get('value')) for j in group if j.get('name') in home})
    return joints, limits, home, semantic


def path_debug_contacts():
    return os.environ.get('AX4LAB_SIM_CONTACT_DEBUG') == '1'


async def prepare():
    from pxr import Gf, UsdGeom, UsdPhysics, PhysxSchema, UsdLux, UsdShade
    import omni.usd
    import omni.timeline
    from isaacsim.core.simulation_manager import SimulationManager
    sys.path.insert(0, str(ROOT / 'integrations/ax4lab'))
    from isaac_workcell import read_scene, write_stage
    STATE.mkdir(parents=True, exist_ok=True)
    snapshot = read_scene()
    (STATE / 'scene-snapshot.json').write_text(json.dumps(snapshot, indent=2))
    write_stage(snapshot, LAB, STATE / 'physics.usda')
    omni.timeline.get_timeline_interface().stop()
    SimulationManager.switch_physics_engine('physx')
    await omni.usd.get_context().open_stage_async(str(STATE / 'physics.usda'))
    stage = omni.usd.get_context().get_stage()
    stage.SetStartTimeCode(0); stage.SetEndTimeCode(86400*60)
    stage.SetTimeCodesPerSecond(60)
    joints, limits, home, semantic = model_contract()
    links = {p.GetName(): p for p in stage.Traverse() if p.HasAPI(UsdPhysics.RigidBodyAPI)}
    material = UsdShade.Material.Define(stage, '/World/ContactMaterial')
    surface = UsdPhysics.MaterialAPI.Apply(material.GetPrim())
    surface.CreateStaticFrictionAttr(.8); surface.CreateDynamicFrictionAttr(.6); surface.CreateRestitutionAttr(0.)
    for prim in list(stage.Traverse()):
        name = prim.GetName()
        if name in ('table_top', 'table_underframe', 'workcell_floor'):
            prim.RemoveAPI(UsdPhysics.ArticulationRootAPI)
            prim.RemoveAPI(UsdPhysics.RigidBodyAPI)
        if name in ('table_mount', 'table_underframe_mount', 'workcell_floor_mount'):
            prim.SetActive(False)
        if (prim.IsA(UsdGeom.Mesh) and prim.HasAPI(UsdPhysics.CollisionAPI)
                and any('/'+side+'_base_link/' in str(prim.GetPath()) for side in ('left','right'))):
            # A single convex hull fills the elbow/wrist recesses and blocks
            # poses that the original MoveIt triangle meshes correctly allow.
            UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr('convexDecomposition')
            decomposition=PhysxSchema.PhysxConvexDecompositionCollisionAPI.Apply(prim)
            decomposition.CreateMaxConvexHullsAttr(64)
            decomposition.CreateErrorPercentageAttr(.5)
            decomposition.CreateShrinkWrapAttr(True)
            decomposition.CreateMinThicknessAttr(.0001)
            decomposition.CreateHullVertexLimitAttr(64)
        if prim.HasAPI(UsdPhysics.RigidBodyAPI) and path_debug_contacts():
            PhysxSchema.PhysxContactReportAPI.Apply(prim).CreateThresholdAttr(0.)
        if prim.HasAPI(UsdPhysics.CollisionAPI):
            contact = PhysxSchema.PhysxCollisionAPI.Apply(prim)
            contact.CreateContactOffsetAttr(.001); contact.CreateRestOffsetAttr(0.)
            UsdShade.MaterialBindingAPI.Apply(prim).Bind(material, materialPurpose='physics')
        if name in joints and prim.IsA(UsdPhysics.Joint):
            angular = joints[name].get('type') == 'revolute'
            drive = UsdPhysics.DriveAPI.Apply(prim, 'angular' if angular else 'linear')
            drive.CreateTypeAttr('force')
            drive.CreateStiffnessAttr(800. if angular else 2000.)
            drive.CreateDampingAttr(40.)
            drive.CreateMaxForceAttr(float(joints[name].find('limit').get('effort')) if angular else 25.)
            drive.CreateTargetPositionAttr(home[name] * (180/3.141592653589793 if angular else 1))
    from gripper_coupling import install as install_gripper_coupling
    install_gripper_coupling(stage)
    for pair in semantic.findall('./disable_collisions'):
        a, b = links.get(pair.get('link1')), links.get(pair.get('link2'))
        if a and b:
            UsdPhysics.FilteredPairsAPI.Apply(a).CreateFilteredPairsRel().AddTarget(b.GetPath())
    for side in ('left', 'right'):
        prim = stage.GetPrimAtPath('/World/Robot/Geometry/world/'+side+'_base_link')
        art = PhysxSchema.PhysxArticulationAPI.Apply(prim)
        art.CreateEnabledSelfCollisionsAttr(True)
        art.CreateSolverPositionIterationCountAttr(32)
        art.CreateSolverVelocityIterationCountAttr(8)
    scene = UsdPhysics.Scene.Define(stage, '/World/PhysicsScene')
    scene.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1)); scene.CreateGravityMagnitudeAttr(9.81)
    physics = PhysxSchema.PhysxSceneAPI.Apply(scene.GetPrim())
    physics.CreateTimeStepsPerSecondAttr(120); physics.CreateSolverTypeAttr('TGS')
    physics.CreateEnableCCDAttr(True); physics.CreateEnableStabilizationAttr(True)
    # Detailed wrist convex parts exceed the default 1024 aggregate-pair slots.
    # Keep a small explicit reserve so PhysX never drops these contacts at startup.
    physics.CreateGpuFoundLostAggregatePairsCapacityAttr(16384)
    UsdLux.DomeLight.Define(stage, '/World/ExecutionLight').CreateIntensityAttr(1000)
    from chamber_lighting import install as install_chamber_lighting
    lights = install_chamber_lighting(stage, LAB, snapshot)
    (STATE / 'chamber-lights.json').write_text(json.dumps({
        'lights': lights, 'intensity_source': 'visual simulation setting, not measured lux'}))
    camera=UsdGeom.Camera.Define(stage,'/World/OverviewCamera')
    camera.CreateFocalLengthAttr(24.);camera.CreateHorizontalApertureAttr(36.)
    # USD's default near plane is 1 stage unit: here that clips everything
    # within one metre when the user dollies toward the workcell.
    camera.CreateClippingRangeAttr(Gf.Vec2f(.001, 100.))
    UsdGeom.Xformable(camera.GetPrim()).MakeMatrixXform().Set(Gf.Matrix4d().SetLookAt(
        Gf.Vec3d(.4,-1.5,1.2),Gf.Vec3d(.3,0,.05),Gf.Vec3d(0,0,1)).GetInverse())
    # Planner colliders come from the composed USD, including pinned bed offsets.
    # This avoids a second geometry conversion with a different transform chain.
    colliders = {}
    asset_indices = {e['id']: json.loads((LAB / 'exports/assets' / e['asset'] / 'index.json').read_text())
                     for e in snapshot['entities'] if e['id'] not in ('bench', 'left_arm', 'right_arm')}
    for prim in stage.Traverse():
        path = str(prim.GetPath())
        if path.startswith('/World/Robot/') or not prim.HasAPI(UsdPhysics.CollisionAPI) or not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        transform = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(0)
        points = [list(transform.Transform(Gf.Vec3d(*v))) for v in mesh.GetPointsAttr().Get()]
        indices = list(mesh.GetFaceVertexIndicesAttr().Get()); faces = []; offset = 0
        for count in mesh.GetFaceVertexCountsAttr().Get():
            for k in range(1, count-1): faces.append([indices[offset], indices[offset+k], indices[offset+k+1]])
            offset += count
        entity = path.split('/')[2]
        number = int(prim.GetName().rsplit('_', 1)[1])
        part = asset_indices[entity]['collisions'][number]
        colliders.setdefault(entity, []).append({'vertices':points, 'triangles':faces,
                                                'name':part['name'], 'link':part.get('link', 'base')})
    # Use the real planner's existing collision archives for printer/furniture.
    # The asset USD also contains very dense visual-detail collision meshes;
    # publishing those made GetPlanningScene four times larger than real MoveIt.
    from scene_contract import runtime_equipment_colliders
    colliders=runtime_equipment_colliders(colliders,snapshot,ROOT/'assets/ax4lab-scene')
    replacements={key for key,parts in colliders.items() if any('runtime_group' in p for p in parts)}
    for entity in replacements:
        stage.GetPrimAtPath('/World/'+entity+'/collisions').SetActive(False)
        for index,part in enumerate(colliders[entity]):
            mesh=UsdGeom.Mesh.Define(stage,f'/World/ExecutionColliders/{entity}_{index}')
            mesh.CreatePointsAttr(part['vertices']);mesh.CreateFaceVertexCountsAttr([3]*len(part['triangles']))
            mesh.CreateFaceVertexIndicesAttr([v for face in part['triangles'] for v in face])
            mesh.CreatePurposeAttr('guide')
            prim=mesh.GetPrim();UsdPhysics.CollisionAPI.Apply(prim)
            UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr('none')
            contact=PhysxSchema.PhysxCollisionAPI.Apply(prim)
            contact.CreateContactOffsetAttr(.001);contact.CreateRestOffsetAttr(0.)
            UsdShade.MaterialBindingAPI.Apply(prim).Bind(material,materialPurpose='physics')
    (STATE / 'collisions.json').write_text(json.dumps(colliders))
    # Surface positions use the same composed USD transforms as PhysX.
    def part_bounds(entity, group, number):
        p = stage.GetPrimAtPath(f'/World/{entity}/{group}/{group}_{number:04d}')
        b = UsdGeom.BBoxCache(0, ['default', 'guide']).ComputeWorldBound(p).ComputeAlignedBox()
        return list(b.GetMin()), list(b.GetMax())
    scale_pan = next(i for i, p in enumerate(asset_indices['scale']['collisions']) if p['name'] == 'pan')
    scale_low, scale_high = part_bounds('scale', 'collisions', scale_pan)
    utm = asset_indices['utm']['parts']
    lower = next(i for i, p in enumerate(utm) if p['name'] == 'LowerPlaten')
    upper = next(i for i, p in enumerate(utm) if p['name'] == 'UpperPlaten')
    lower_low, lower_high = part_bounds('utm', 'parts', lower)
    upper_low, upper_high = part_bounds('utm', 'parts', upper)
    def surface(low, high):
        return {'x': (low[0]+high[0])/2, 'y': (low[1]+high[1])/2,
                'z': high[2], 'size': min(high[0]-low[0], high[1]-low[1])}
    supports = {'scale_pan': surface(scale_low, scale_high),
                'utm_platen': dict(surface(lower_low, lower_high), ceiling=upper_low[2]-lower_high[2])}
    (STATE / 'supports.json').write_text(json.dumps(supports, indent=2))
    stage.GetRootLayer().Save()
    return snapshot, limits, home


def add_specimen(position, size=.0256, mass=.02):
    """A dynamic calibration cube. No robot attachment or kinematic grasp."""
    from pxr import Gf, UsdGeom, UsdPhysics, PhysxSchema, UsdShade
    import omni.usd
    stage = omni.usd.get_context().get_stage()
    cube = UsdGeom.Cube.Define(stage, '/World/TestSpecimen')
    cube.CreateSizeAttr(size)
    cube.AddTranslateOp().Set(Gf.Vec3d(*position))
    cube.CreateDisplayColorAttr([Gf.Vec3f(.8, .06, .08)])
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
    UsdPhysics.RigidBodyAPI.Apply(cube.GetPrim())
    UsdPhysics.MassAPI.Apply(cube.GetPrim()).CreateMassAttr(mass)
    PhysxSchema.PhysxRigidBodyAPI.Apply(cube.GetPrim()).CreateEnableCCDAttr(True)
    UsdShade.MaterialBindingAPI.Apply(cube.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath('/World/ContactMaterial')), materialPurpose='physics')
    return cube.GetPrim()
