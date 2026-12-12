"""Shared scene contract. SI transforms, no device commands."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json, time
from pathlib import Path
import numpy as np
from layout import ROOT, transforms
from bed_calibration import bed_offset_m

RUNTIME=RUNTIME_ROOT/'.runtime/workcell-scene'

def snapshot(layout):
    tf=transforms(layout)
    return {'schema':'ax4lab.scene.v1','revision':layout['revision'],
            'bed_revision':layout.get('bed_revision',0), 'frame':'world',
            'entities':[{**e,'world_transform':tf[e['id']].tolist(),
                         'bed_offset_m':bed_offset_m(e) if e['asset']=='printer' else 0.}
                        for e in layout['entities']]}

def bed_tracking(layout):
    try:
        reading=json.loads((RUNTIME.parent/'grasp-search/tracking-surfaces.json').read_text())
        fresh=(reading.get('layout_revision')==layout['revision']
               and reading.get('bed_revision',0)==layout.get('bed_revision',0)
               and 0<=time.time()-reading.get('timestamp',0)<3)
    except (OSError,ValueError,TypeError):
        fresh=False
    observed=reading.get('observed_bed_down_mm',{}) if fresh else {}
    return {e['id']:{'state':'tracking' if e['id'] in observed else 'holding',
                     'observed_down_mm':observed.get(e['id'])}
            for e in layout['entities'] if e['asset']=='printer'}

def status():
    out={}
    for name in ('moveit','isaac'):
        try:
            d=json.loads((RUNTIME/(name+'-status.json')).read_text())
            d['connected']=time.time()-d.get('timestamp',0)<8 and d.get('state')=='connected'
            if time.time()-d.get('timestamp',0)>=8 and d.get('state')!='standby':d['state']='disconnected'
        except (OSError,ValueError):d={'connected':False,'state':'disconnected'}
        out[name]=d
    return out

def atomic_json(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False));tmp.replace(path)

def validate_fixed_mounts(entities,expected):
    for e in entities:
        name=e['id']
        if name in expected and not np.allclose(np.asarray(e['world_transform']),expected[name],atol=1e-6):
            raise ValueError('Robot/table mount changed: reload the robot model ('+name+')')
