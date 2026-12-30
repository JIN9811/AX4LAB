"""Offline dimensional, resource and placement checks; never starts ROS."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import hashlib,json,sys
from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np
from layout import ROOT,transforms
from desk_geometry import TOP_MM, TOP_THICKNESS_MM, APRON_HEIGHT_MM, FLOOR_MM
sys.path.insert(0,str(WORK_ROOT/'usd-model-deps'))
from pxr import Usd,UsdGeom
from export import read_asset
from moveit_export import PKG,build_model
layout=json.loads((STATE_ROOT/'layout.json').read_text());tf=transforms(layout);a=read_asset('desk');v=np.vstack([p['vertices'] for p in a['parts']]);dims=(v.max(0)-v.min(0))*1000;assert np.allclose(dims,[1600,600,TOP_MM],atol=.01),dims
legs=[p for p in a['parts'] if p['name'].startswith('leg_')];assert len(legs)==4
for leg in legs:
 b=leg['vertices'];extent=(b.max(0)-b.min(0))*1000;c=(b.max(0)+b.min(0))/2*1000;assert np.allclose(extent[:2],[40,40],atol=.02);assert np.allclose(np.abs(c[:2]),[769,269],atol=.01)
assert len([p for p in a['parts'] if p['name'].startswith('frame_fork_')])==4
# Front edge for desk rotated -90 degrees is its local -Y. Overlap fixed at350.
front=tf['desk']@np.array([0,-.3,TOP_MM/1000,1]);assert abs(front[0]-.55)<1e-7
assert abs(front[2]-(FLOOR_MM+TOP_MM)/1000)<1e-7
top=next(p['vertices'] for p in a['collisions'] if p['name']=='tabletop')
np.testing.assert_allclose([top[:,2].min(),top[:,2].max()],[(TOP_MM-TOP_THICKNESS_MM)/1000,TOP_MM/1000],atol=1e-7)
foam=read_asset('foamboard');fv=foam['parts'][0]['vertices'];assert abs(np.ptp(fv[:,0])-.005)<1e-7
assert abs(np.ptp(fv[:,2])-APRON_HEIGHT_MM/1000)<1e-7
assert abs(tf['foamboard'][2,3]+fv[:,2].max()-(front[2]-TOP_THICKNESS_MM/1000))<1e-7
scale=RUNTIME_ROOT/'assets/cas_mwii_plus_300/preview_mesh.npz';sd=np.load(scale);a=read_asset('scale');assert len(a['parts'])==38
for i,p in enumerate(a['parts']):assert np.allclose(p['vertices'],sd[f'{i}_v'],atol=1e-7);assert np.array_equal(p['faces'],sd[f'{i}_f'])
robot=E.parse(ROOT/'exports/workcell.urdf').getroot();original=E.fromstring(build_model(PKG/'vendor',managed_grippers=True)[0]);joints={j.get('name'):j for j in robot.findall('joint')}
for j in original.findall('joint'):
 other=joints[j.get('name')];assert j.get('type')==other.get('type')
 for tag in ['axis','limit','mimic']:
  a,b=j.find(tag),other.find(tag);assert (a is None and b is None) or (a is not None and b is not None and a.attrib==b.attrib)
meshcount=0
for mesh in robot.findall('.//mesh'):
 assert (ROOT/'exports'/mesh.get('filename')).is_file(),mesh.get('filename');meshcount+=1
stage=Usd.Stage.Open(str(ROOT/'exports/workcell.usda'));assert stage and UsdGeom.GetStageMetersPerUnit(stage)==1
for e in layout['entities']:
 prim=stage.GetPrimAtPath('/World/'+e['id']);assert prim
 got=np.array(UsdGeom.Xformable(prim).GetLocalTransformation()).T;assert np.allclose(got,tf[e['id']])
assert all('monitor' not in e['id'] for e in layout['entities'])
report=dict(passed=True,desk_dimensions_mm=dims.tolist(),four_legs_outer_diameter_mm=40,leg_center_insets_mm=[31,31],edge_to_leg_gap_mm=11,desk_front_world_x_mm=front[0]*1000,desk_overlap_mm=350,foamboard_thickness_mm=5,cas_mesh_reused_exactly=True,original_robot_joint_types_axes_limits_preserved=True,urdf_mesh_resources=meshcount,usd_placements_match_layout=True,hardware_commands_sent=False)
(STATE_ROOT/'evidence/verification.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
