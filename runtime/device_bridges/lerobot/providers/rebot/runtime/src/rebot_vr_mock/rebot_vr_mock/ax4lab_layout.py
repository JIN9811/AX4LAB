"""Read-only validated equipment pose adapter for the AX4LAB scene bridge."""
import json
from pathlib import Path
import numpy as np
STATE=Path('/workspace/.runtime/workcell-scene/layout.json')

def scene_revisions(scene):
    """The fixed equipment layout and printer bed motion have independent versions."""
    return scene.get('revision'), scene.get('bed_revision', 0)


def equipment_pose(name,path=STATE):
 try:d=json.loads(Path(path).read_text())
 except (OSError,ValueError):return None
 if d.get('schema')!='ax4lab.scene.v1':return None
 e=next((e for e in d.get('entities',[]) if e.get('id')==name),None)
 if e is None:return None
 t=np.asarray(e.get('world_transform'),float)
 if t.shape!=(4,4) or not np.isfinite(t).all() or not np.allclose(t[3],[0,0,0,1]) or np.max(np.abs(t[:3,3]))>10:raise ValueError('Invalid scene transform')
 if not np.allclose(t[:3,:3].T@t[:3,:3],np.eye(3),atol=1e-6) or abs(np.linalg.det(t[:3,:3])-1)>1e-6:raise ValueError('Non-rigid transform')
 return d['revision'],t

def synchronization_state(applied,wanted,scale,utm,source_error=None):
    if source_error:return 'disconnected',source_error
    if applied is None or applied!=wanted:return 'pending','Applying saved scene'
    waiting=[]
    if scale.get('layout_revision')!=applied:waiting.append('scale')
    if utm.get('layout_revision')!=applied or not utm.get('applied') or utm.get('gap_mm') is None:waiting.append('utm')
    return ('pending','Waiting for '+ '/'.join(waiting)) if waiting else ('connected','')
