"""Offline checks for the flush cleaning recess and door removal."""
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from pxr import Usd, UsdGeom, UsdPhysics
from runtime import EquipmentState

ROOT = Path(__file__).resolve().parent
data = json.loads((ROOT/'scene.json').read_text())
parts = {p['name']: p for p in data['parts']}
dimensions=json.loads((ROOT/'interior_dimensions.json').read_text())


def front_hit(name, x, z):
    part = parts[name]
    tri = np.asarray(part['vertices'])[np.asarray(part['faces'])]
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    e1, e2 = b-a, c-a
    direction = np.array([0., 1., 0.])
    h = np.cross(direction, e2)
    det = (e1*h).sum(1)
    active = abs(det) > 1e-14
    inv = np.divide(1, det, out=np.zeros_like(det), where=active)
    s = np.array([x, 0., z])-a
    u = inv*(s*h).sum(1)
    q = np.cross(s, e1)
    v = inv*(q*direction).sum(1)
    t = inv*(q*e2).sum(1)
    hits = t[active & (u >= 0) & (v >= 0) & (u+v <= 1) & (t > 0)]
    return float(hits.min()) if len(hits) else None


samples = [front_hit('interior_rear_liner', x, z)
           for x in (-.120, -.110, -.045, -.030) for z in (.280, .300, .320)]
samples += [front_hit('interior_purge_body', -.077, z) for z in (.265, .280, .295)]
assert all(y is not None and abs(y-.174) < 1e-7 for y in samples), samples
assert front_hit('interior_rear_liner', -.077, .265) is None, 'Wall intersects cleaning pocket'
rear_vertices=np.asarray(parts['interior_rear_liner']['vertices'])
purge_vertices=np.asarray(parts['interior_purge_body']['vertices'])
rear_top=float(rear_vertices[:,2].max())
purge_top=float(purge_vertices[:,2].max())
assert abs(rear_top-purge_top)<1e-7, f'Rear shoulders stand {(rear_top-purge_top)*1000:.1f} mm above cleaning receptacle'
for x in (-.120,-.035):
    assert front_hit('interior_rear_liner',x,purge_top+.005) is None, 'Raised wall remains beside cleaning receptacle'
for side,glass_name in [('left','g01_b000'),('right','g02_b000')]:
    glass=np.asarray(parts[glass_name]['vertices'])
    vent=np.asarray(parts[f'interior_{side}_upper_outlet']['vertices'])
    trim=np.asarray(parts[f'interior_{side}_window_trim']['vertices'])
    assert abs(np.ptp(trim[:,2])-.100)<1e-7, 'Window perimeter should retain the photographed ~100 mm height'
    clear_low,clear_high=np.asarray(dimensions['side_window']['clear_z_mm'])/1000
    assert abs(clear_high-clear_low-.080)<1e-7
    assert glass[:,2].min()<clear_low and glass[:,2].max()>clear_high
    assert clear_low-vent[:,2].max()>.004, 'Upper side outlet must be below the clear window'
    assert np.abs(vent[:,0]).min()>.177, 'Outlet should adjoin the liner instead of floating in the chamber'
hinges = ('g03_b001', 'g03_b002')
for name in hinges:
    assert parts[name]['link'] == 'base'
    assert any(c['name'] == name and c['link'] == 'base' for c in data['collisions'])

tree = ET.parse(ROOT/'exports/x2d_combo_door_removed.urdf')
door = tree.find("link[@name='x2d_door']")
assert door is not None and not list(door)
for name in hinges:
    assert tree.find(f"link[@name='x2d_base']/collision[@name='{name}_collision']") is not None

state = EquipmentState()
stage = Usd.Stage.Open(str(ROOT/'exports/x2d_combo.usdc'))
stage.SetEditTarget(stage.GetSessionLayer())
for installed in (True, False, True):
    state.configure(door_installed=installed)
    state.apply_usd(stage)
    assert UsdGeom.Imageable(stage.GetPrimAtPath('/X2D/door')).ComputeVisibility() == ('inherited' if installed else 'invisible')
    for c in data['collisions']:
        prim = stage.GetPrimAtPath(f"/X2D/{c['link']}/Collisions/{c['name']}")
        if c['link'] == 'door' or c['name'] in hinges:
            assert UsdPhysics.CollisionAPI(prim).GetCollisionEnabledAttr().Get() == (installed if c['link'] == 'door' else True)
report = dict(hardware_connected=False, passed=True, flat_face_y_m=samples,
              cleaning_pocket_clear=True, door_removed_urdf_preserves_hinges=True,
              rear_shoulder_height_m=rear_top, cleaning_receptacle_top_m=purge_top,
              side_outlets_below_windows=True,
              usd_door_visual_collision_toggle_and_restore=True)
(ROOT/'exports/chamber_options_validation.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
