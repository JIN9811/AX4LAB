"""Geometric interior checks, independent of any live robot environment."""
import json
from pathlib import Path
import numpy as np
import trimesh
from pxr import Usd,UsdLux
from model import load_model,pose_transforms

ROOT=Path(__file__).resolve().parent
params,links,parts=load_model();by_name={p['name']:p for p in parts}

def vertical_hits(part,x,y):
    tri=part['vertices'][part['faces']]
    a,b,c=tri[:,0],tri[:,1],tri[:,2]
    e1=b-a;e2=c-a;direction=np.array([0.,0.,1.])
    h=np.cross(np.broadcast_to(direction,e2.shape),e2);det=np.einsum('ij,ij->i',e1,h)
    active=np.abs(det)>1e-14
    s=np.array([x,y,-1.])-a;inv=np.divide(1,det,out=np.zeros_like(det),where=active)
    u=inv*np.einsum('ij,ij->i',s,h);q=np.cross(s,e1)
    v=inv*q[:,2];t=inv*np.einsum('ij,ij->i',e2,q)
    return int(np.sum(active&(u>=0)&(v>=0)&(u+v<=1)&(t>0)))

report=dict(hardware_connected=False,checks={})
y_shift=params['dimensions'].get('bed_assembly_y_offset_mm',{}).get('value',0)/1000
dim=json.loads((ROOT/'interior_dimensions.json').read_text())
axes=[(tuple(screw),tuple(dim['bed_support']['guide_axes_mm'][i])) if i<2 else (tuple(screw),) for i,screw in enumerate(dim['bed_support']['rod_axes_mm'])]
for i,pairs in enumerate(axes):
    seat=by_name[f'interior_bed_seat_{i}']
    assert seat['link']=='bed_z'
    for x,y in pairs:assert vertical_hits(seat,x/1000,(y+10)/1000)==0,(i,x,y)
    # An off-axis solid point must be detected (guard against empty meshes).
    sx,sy=pairs[0];assert vertical_hits(seat,(sx+(8 if i==2 else (-6 if sx<0 else 6)))/1000,(sy+10)/1000)>0
report['checks']['five_seat_bores_clear_three_screws_two_outboard_guides']=True
for i,pairs in enumerate(axes):
    p=by_name[f'interior_z_leadscrew_{i}']
    m=trimesh.Trimesh(p['vertices'],p['faces'],process=True)
    assert m.is_watertight and m.is_winding_consistent and m.volume>0
    x,y=pairs[0]
    r=np.linalg.norm(p['vertices'][:,:2]-np.array([x/1000,y/1000+y_shift]),axis=1)
    assert abs(r.max()-.004)<1e-8 and np.any((r>.0032)&(r<.0034))
    assert p['link']=='base'
    if i<2:
        assert by_name[f'interior_z_guide_{i}']['link']=='base'
        guide=by_name[f'interior_z_guide_{i}']['vertices']
        # Polygonized cylinders have a ~1.5 micrometre AABB-centre bias.
        assert abs((guide[:,0].min()+guide[:,0].max())/2-pairs[1][0]/1000)<5e-6
        assert abs(pairs[1][0])>abs(pairs[0][0]),'Both front guides must be outboard, as shown in the user TOP view'
        assert pairs[1][1]>pairs[0][1],'Guides are behind the front screws in the top view'
        for name in ('front_upper_cap','front_upper_lip','guide_top_collar','guide_lower_socket'):
            p=by_name[f'interior_{name}_{i}'];gx,gy=pairs[1]
            assert vertical_hits(p,gx/1000,gy/1000+y_shift)==0,name
assert 'interior_z_guide_2' not in by_name and 'interior_bed_guide_bushing_2' not in by_name
for i in (7,8,10,11,13,14):assert f'g05_b{i:03d}' not in by_name
report['checks']['x2d_three_threaded_screws_two_guides_and_bored_end_caps']=True
camera=by_name['interior_live_camera']['vertices']
cap=by_name['interior_front_upper_cap_0']['vertices']
assert camera[:,2].min()>cap[:,2].max()
report['checks']['camera_sits_above_left_end_cover']=True
dim=json.loads((ROOT/'interior_dimensions.json').read_text())
for i in (0,1):
    rim=by_name[f'interior_front_upper_lip_{i}']['vertices']
    assert abs(rim[:,2].max()*1000-dim['side_liners']['window_sill_z_mm'])<1e-5
    roof=by_name[f'interior_front_upper_cap_{i}']['vertices'][:,2].max()
    assert by_name[f'interior_z_guide_{i}']['vertices'][:,2].max()<roof
    assert by_name[f'interior_z_leadscrew_{i}']['vertices'][:,2].max()<roof
report['checks']['front_hood_rim_follows_side_outlet_and_rods_end_inside_hood']=True
def bounds(name):
    v=by_name[name]['vertices'];return np.array([v.min(0),v.max(0)])
def overlap(a,b):return np.minimum(a[1],b[1])-np.maximum(a[0],b[0])
report['height_review']={'physical_calibration':False,'arms':[]}
for i in (0,1):
    assert f'interior_front_cap_mount_{i}' not in by_name,'Unverified bridge bracket must not be presented as real hardware'
    cap=bounds(f'interior_front_upper_cap_{i}')
    cap_parts=[bounds(f'interior_{n}_{i}') for n in ('front_upper_cap','front_upper_lip','guide_top_collar','front_upper_screws','front_cap_flange')]
    assembly=np.array([np.min([a[0] for a in cap_parts],axis=0),np.max([a[1] for a in cap_parts],axis=0)])
    for glass_name in ['g01_b000','g02_b000','g00_b012']:
        assert np.any(overlap(assembly,bounds(glass_name))<0),'End-cover assembly intersects fixed glass'
    glass=bounds('g04_b000')+np.array(links['door']['origin'])
    assert np.any(overlap(assembly,glass)<0),'End-cover assembly intersects closed front glass'
    outer=assembly[0,0] if i==0 else assembly[1,0]
    side=bounds('g01_b000' if i==0 else 'g02_b000')
    gap=outer-side[1,0] if i==0 else side[0,0]-outer
    assert gap>.001
    flange=bounds(f'interior_front_cap_flange_{i}')
    post=bounds('g00_b007' if i==0 else 'g00_b009')
    assert np.all(overlap(flange,post)>0),'Visible fixing flange must reach the front frame'
    assert np.all(overlap(flange,cap)>0),'Hood must reach its visible fixing flange'
    # This is an AABB separation proof, not a claim of factory dimensions.
    report['height_review']['arms'].append(dict(side='left' if i==0 else 'right',
        cap_body_z_mm=(cap[:,2]*1000).tolist(),side_glass_z_mm=(side[:,2]*1000).tolist(),
        side_glass_x_gap_mm=round(float(gap*1000),4),
        top_glass_z_gap_mm=round(float((bounds('g00_b012')[0,2]-assembly[1,2])*1000),4),
        side_glass_z_overlap_mm=round(float(max(0,overlap(cap,side)[2])*1000),4)))
report['checks']['no_invented_brackets_and_end_covers_separate_from_glass']=True
for side in ('left','right'):
    for part in ('side_liner','window_sill','upper_outlet','outlet_ribs'):
        assert f'interior_{side}_{part}' in by_name
    liner=bounds(f'interior_{side}_side_liner')
    assert liner[1,1]-liner[0,1]>.20
    assert abs(liner[1,2]-bounds('interior_purge_body')[1,2])<1e-6, 'Side liner must meet the corrected rear rim height'
    assert by_name[f'interior_{side}_side_liner']['link']=='base'
assert 'assembly_aux_blower' not in by_name and 'assembly_heater_cover' not in by_name
assert bounds('interior_rear_grille_frame')[0,0]>0
assert bounds('interior_rear_grille_frame')[1,2]-bounds('interior_rear_grille_frame')[0,2]>.20
report['checks']['both_opaque_side_liners_outlets_and_tall_right_rear_grille']=True
purge=bounds('interior_purge_body')
assert purge[1,0]<0,'X2D purge wiper belongs left of the rear centre screw in a FRONT view'
assert purge[0,1]>.12,'Wiper belongs on rear chamber wall'
report['checks']['purge_on_correct_side']=True
for i in range(18,32):assert f'g05_b{i:03d}' not in by_name
for i in range(3):assert f'photo_bed_knob_{i}' not in by_name
report['checks']['superseded_grille_and_generic_knobs_absent']=True
stage=Usd.Stage.Open(str(ROOT/'exports/x2d_combo.usdc'))
light=UsdLux.RectLight(stage.GetPrimAtPath('/X2D/base/ChamberLight'))
assert light and light.GetIntensityAttr().Get()>0
assert light.GetPrim().GetCustomData()['calibrated'] is False
report['checks']['usd_chamber_light_and_uncalibrated_tag']=True
for down in [0,80,160,260]:
    _,t=pose_transforms(links,params['default_pose']|dict(bed_down_mm=down))
    for pairs in axes:
        for x,y in pairs:
            xy=t['bed_z']@np.array([x/1000,(y+10)/1000,0,1])
            assert np.max(np.abs(xy[:2]-np.array([x/1000,y/1000+y_shift])))<1e-9
    for i in range(3):
        nut=bounds(f'interior_bed_lead_nut_{i}')[:,2]+t['bed_z'][2,3]
        screw=bounds(f'interior_z_leadscrew_{i}')[:,2]
        assert nut[0]>screw[0] and nut[1]<screw[1],(i,down,'Lead nut leaves threaded travel')
report['checks']['bed_seats_follow_z_without_horizontal_axis_drift']=True
report['checks']['lead_nuts_remain_on_threads_over_preview_bed_travel']=True
report['passed']=True
(ROOT/'exports/interior_validation.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
