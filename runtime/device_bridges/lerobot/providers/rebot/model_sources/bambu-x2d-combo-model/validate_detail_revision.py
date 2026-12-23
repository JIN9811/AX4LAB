"""Offline acceptance checks for the user-photo/blank-LCD/extruder revision."""
import json
import numpy as np
from model import ROOT, load_model, collision_parts, pose_transforms

params,links,parts=load_model()
by={p['name']:p for p in parts}
collision_names={p['name'] for p in collision_parts(parts)}
checks={}
assert {p['name'] for p in parts if p['name'].startswith('g08_')}=={'g08_b000','g08_b001','g08_b002'}
assert by['g08_b002']['color']=='#030405' and by['g08_b002'].get('emission_strength',0)==0
checks['black_lcd_without_buttons_icons_or_status_cards']=True
for n in ('brand','model'):
    part=by['photo_fascia_print_'+n]
    assert np.ptp(part['vertices'][:,1])<1e-12
    assert np.allclose(part['vertices'][:,1],-.20302)
    assert part['name'] not in collision_names
assert not any(f'g00_b{i:03}' in by for i in range(14,70))
checks['flat_fascia_ink_no_raised_letters_or_collision']=True
assert not any('ptfe_stub' in p or 'cable_chain' in p for p in by)
checks['flexible_tubes_and_chain_excluded']=True
for suffix in (0,2):
    assert by['photo_drive_belt_'+('A' if suffix==0 else 'B')]['link']=='base'
    rail=by[f'photo_y_rail_{suffix}']['vertices']
    rail_z=(rail[:,2].min()+rail[:,2].max())/2
    xrod_z=[(by[f'g05_b00{i}']['vertices'][:,2].min()+by[f'g05_b00{i}']['vertices'][:,2].max())/2 for i in (0,1)]
    assert abs(rail_z-(sum(xrod_z)/2+.3422))<3e-6
checks['side_belts_and_centered_y_guide_layout']=True
assert 'photo_head_motor' not in by and 'photo_head_controller_fins' not in by
for name in ('motor','housing','front_cover','reduction_gear','pinion','driven_block','tension_spring','sensor_carrier_0','sensor_carrier_1','feed_roller_0','feed_roller_1'):
    assert by['photo_extruder_'+name]['link']=='toolhead_x'
# The round servo must fit in the gap between the two X rods.
motor=by['photo_extruder_motor']['vertices']
assert motor[:,2].min()>by['g05_b000']['vertices'][:,2].max()
assert motor[:,2].max()<by['g05_b001']['vertices'][:,2].min()
checks['main_extruder_components_and_motor_rod_clearance']=True
for part in ('photo_camera_cover','photo_extruder_motor','photo_extruder_reduction_gear'):
    assert by[part]['link']=='toolhead_x'
for part in ('photo_heatbed_front_skirt','photo_heatbed_calibration_tab'):
    assert by[part]['link']=='bed_z'
left=np.ptp(by['interior_left_panel_vent_frame']['vertices'],axis=0)
right=np.ptp(by['interior_right_panel_vent_frame']['vertices'],axis=0)
assert left[2]>left[1] and right[1]>right[2]
checks['asymmetric_side_vents']=True
_,default=pose_transforms(links,params['default_pose'])
_,moved=pose_transforms(links,params['default_pose']|dict(head_x_mm=228,head_y_mm=68,bed_down_mm=220))
assert np.allclose((moved['toolhead_x']-default['toolhead_x'])[:3,3],[.1,-.06,0])
assert np.allclose((moved['bed_z']-default['bed_z'])[:3,3],[0,0,-.06])
checks['camera_extruder_and_bed_details_follow_existing_joints']=True
report=dict(hardware_connected=False,passed=True,checks=checks,
    limitation='Geometric consistency and source-photo structure only; no manufacturer dimensional calibration, extrusion dynamics or live-printer validation.')
(ROOT/'exports/detail_revision_validation.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
