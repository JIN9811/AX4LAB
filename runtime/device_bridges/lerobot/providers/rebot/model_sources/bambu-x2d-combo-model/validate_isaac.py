#!/usr/bin/env python3
"""Headless PhysX contact/kinematic checks. No ROS or hardware connections."""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--report', type=Path)
args = parser.parse_args()

from isaacsim import SimulationApp
app = SimulationApp({'headless': True, 'extra_args': ['--/app/asyncRendering=false']})

import numpy as np
from pxr import Gf, Usd, UsdGeom, UsdPhysics, UsdUtils, PhysxSchema
from omni.physx import get_physx_simulation_interface, get_physx_interface, get_physx_scene_query_interface
from runtime import ROOT, EquipmentState

state = EquipmentState()
stage = Usd.Stage.CreateInMemory()
stage.GetRootLayer().subLayerPaths = [str(ROOT/'exports/x2d_combo.usdc')]
UsdGeom.SetStageMetersPerUnit(stage, 1.0)
UsdGeom.SetStageUpAxis(stage, 'Z')
scene = UsdPhysics.Scene.Define(stage, '/PhysicsScene')
scene.CreateGravityDirectionAttr(Gf.Vec3f(0,0,-1))
scene.CreateGravityMagnitudeAttr(9.81)
PhysxSchema.PhysxSceneAPI.Apply(scene.GetPrim()).CreateEnableGPUDynamicsAttr(False)
report = {'isaac_version': '6.2.0', 'hardware_connected': False, 'checks': {},
          'physical_calibration': 'pending; passing checks do not validate real dimensions'}
sim = get_physx_simulation_interface()
physx = get_physx_interface()
query = get_physx_scene_query_interface()
stage_id = UsdUtils.StageCache.Get().Insert(stage).ToLongInt()
sim.attach_stage(stage_id)
clock = 0.0

def step(n=1):
    global clock
    for _ in range(n):
        sim.simulate(1/120, clock)
        sim.fetch_results()
        clock += 1/120
    physx.update_transformations(False, True, True)

def cast(origin, direction, distance):
    return query.raycast_closest(Gf.Vec3f(*origin), Gf.Vec3f(*direction), distance)

try:
    step(2)
    # Ray between the door and chassis: exact cavity, not an enclosure hull.
    hit = cast([0,-.32,.24], [0,1,0], .13)
    assert hit['hit'], 'Closed door must block entry'
    report['checks']['closed_door_blocks_entry'] = str(hit['collision'])
    state.update(door_deg=105)
    state.apply_usd(stage)
    step(3)
    assert not cast([0,-.32,.24], [0,1,0], .13)['hit'], 'Open door cavity was sealed by collision approximation'
    report['checks']['open_door_clears_entry'] = True
    # Head/gantry translate together; bed collision follows its updated pose.
    heights = []
    for bed_down in [160., 180., 140.]:
        state.update(bed_down_mm=bed_down,head_x_mm=60,head_y_mm=210)
        state.apply_usd(stage)
        step(3)
        bed_z = state.transforms()['bed_z'][2,3]
        hit = cast([.08,-.07,bed_z+.03], [0,0,-1], .05)
        assert hit['hit'] and 'official_build_plate' in str(hit['collision']), hit
        error = abs(float(hit['position'][2])-bed_z)
        assert error < 1e-5, error
        heights.append({'bed_down_mm':bed_down,'surface_z_m':float(hit['position'][2]),'error_m':error})
    report['checks']['moving_plate_surface'] = heights
    head_checks=[]
    for hx,hy in [(60.,210.),(200.,60.)]:
        state.update(head_x_mm=hx,head_y_mm=hy)
        state.apply_usd(stage)
        step(3)
        tip=state.transforms()['toolhead_x'][:3,3]
        hit=cast((tip+np.array([0,0,-.005])).tolist(),[0,0,1],.01)
        assert hit['hit'] and 'g06_b015' in str(hit['collision']),hit
        error=float(np.linalg.norm(np.array(hit['position'])-tip))
        assert error < 1e-5,error
        head_checks.append({'head_xy_mm':[hx,hy],'tip_error_m':error})
    report['checks']['moving_nozzle_collision']=head_checks
    # Synthetic specimen confirms actual simulated contact, not just a mesh load.
    bed_z = state.transforms()['bed_z'][2,3]
    cube = UsdGeom.Cube.Define(stage,'/ContactProbe')
    cube.CreateSizeAttr(.02)
    cube.AddTranslateOp().Set(Gf.Vec3d(.08,-.07,bed_z+.04))
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
    UsdPhysics.RigidBodyAPI.Apply(cube.GetPrim())
    UsdPhysics.MassAPI.Apply(cube.GetPrim()).CreateMassAttr(.02)
    contact = PhysxSchema.PhysxCollisionAPI.Apply(cube.GetPrim())
    contact.CreateContactOffsetAttr(.0005)
    contact.CreateRestOffsetAttr(0)
    step(300)
    center = np.array(UsdGeom.XformCache().GetLocalToWorldTransform(cube.GetPrim())).T[:3,3]
    error = abs(center[2]-.01-bed_z)
    assert error < .001, (center.tolist(),bed_z,error)
    report['checks']['20mm_probe_resting_on_bed'] = {'center_m':center.tolist(),'bottom_error_m':float(error)}
    report['passed'] = True
finally:
    sim.detach_stage()
    target = args.report or ROOT/'exports/isaac_validation.json'
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(report,indent=2))
    print('X2D_ISAAC_REPORT',json.dumps(report))
    app.close()
