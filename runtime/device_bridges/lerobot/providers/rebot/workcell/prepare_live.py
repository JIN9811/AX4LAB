"""Generate small kinematics metadata for the shared live view."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import sys,json,gzip
from pathlib import Path
R=Path(__file__).resolve().parent;VR=RUNTIME_ROOT;sys.path.insert(0,str(VR/'tools'))
from export_workcell_preview import scene_data
scene=scene_data();robot=scene['robot']
(R/'assets/robot-kinematics.json').write_text(json.dumps(robot,separators=(',',':')))
u=json.loads(gzip.decompress((VR/'src/rebot_vr_mock/assets/qm100t/preview.json.gz').read_bytes()))
m=json.loads((R/'assets/utm.json').read_text());group={p['name']:p['group'] for p in u['parts']}
for kind in ('parts','collisions'):
 for p in m[kind]:p['group']=group[p['name']] if kind=='parts' else p['name']
(R/'assets/utm.json').write_text(json.dumps(m,separators=(',',':')))
kin=json.loads((VR/'src/rebot_vr_mock/assets/qm100t/model.json').read_text())['kinematics']
kin['reference_gap_mm']=u['kinematics']['default_gap']*1000
kin['calibrated_gap_mm']=scene['config']['utm']['gap_mm']
(R/'assets/utm-kinematics.json').write_text(json.dumps(kin))
