"""Connection, motion and metric/geometry checks; no hardware access."""
import json
import numpy as np
from model import ROOT,load_model,pose_transforms
from drive_geometry import path,belt_mesh
from runtime import EquipmentState
params,links,parts=load_model();by={p['name']:p for p in parts};report={}
for side in ('A','B'):
 lengths=[]
 for x,y in [(0,0),(0,256),(256,0),(256,256),(83,193),(128,128)]:
  p=path(side,x,y);lengths.append(float(np.linalg.norm(np.diff(p,axis=0),axis=1).sum()))
  # Nonadjacent path segments must not cross the same belt.
  def cross(a,b):return a[0]*b[1]-a[1]*b[0]
  for i,(a,b) in enumerate(zip(p,p[1:])):
   for c,d in zip(p[i+2:],p[i+3:]):
    assert not(cross(b-a,c-a)*cross(b-a,d-a)<-1e-8 and cross(d-c,a-c)*cross(d-c,b-c)<-1e-8),(side,x,y,'self crossing')
  v,f=belt_mesh(side,x,y);part=by['photo_drive_belt_'+side]
  affine=part['vertices']+np.array(part['deform']['dx'])*(x-128)+np.array(part['deform']['dy'])*(y-128)
  assert np.allclose(affine,v/1000,atol=1e-9)
  # All endpoints move with the toolhead while the outer motors stay fixed.
  default=path(side,128,128)
  assert np.allclose(p[[0,-1]]-default[[0,-1]],[x-128,y-128])
 assert np.ptp(lengths)<1e-7
 report[side+'_belt_length_mm']=lengths[0]
report['belts_connected_and_constant_length_over_xy_travel']=True
report['idler_count']=sum(p['label']=='CoreXY idler' for p in parts)
assert report['idler_count']==12
assert sum(p['label'].startswith('CoreXY rear motor') for p in parts)==2
assert sum(p['label']=='Toolhead belt-end clamp' for p in parts)==4
cb=by['photo_heatbed_calibration_tab']['vertices']*1000
assert np.allclose((cb.min(0)+cb.max(0))/2,[142,0,-1.75],atol=1e-5)
assert np.allclose(np.ptp(cb,axis=0),[18,52,1.5],atol=1e-5)
plate=by['official_build_plate']['vertices']*1000
assert abs(cb[:,0].min()-plate[:,0].max()-4)<1e-5
report['thin_centered_board_with_gap']=True
for selection in (0,20.5):
 state=EquipmentState();state.update(nozzle_select_mm=selection)
 t=state.transforms();expected=pose_transforms(links,state.pose)[1]
 assert all(np.allclose(t[k],expected[k]) for k in t)
 cap=t['nozzle_blocker'][:3,3]
 tip=t['toolhead_x'][:3,3]+([.0205,0,.004] if selection==0 else [0,0,0])
 assert np.allclose(cap,tip)
 if selection==20.5:assert np.isclose(t['aux_hotend'][2,3]-t['toolhead_x'][2,3],-.004)
report['cap_selects_inactive_nozzle_and_auxiliary_lift_is_coupled']=True
report['limitation']='Hidden belt routing/pulley dimensions and auxiliary +4/-4 mm switching positions are unmeasured visual reconstructions. Path length is not OEM 1444 mm manufacturing routing. No belt tension, gearing or printer commands simulated.'
report['passed']=True
(ROOT/'exports/drive_revision_validation.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
