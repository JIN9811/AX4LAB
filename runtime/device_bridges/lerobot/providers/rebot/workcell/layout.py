"""Model placement only. Never imports ROS or connects to equipment."""
import copy,json,math
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
ROOT=Path(__file__).resolve().parent

def matrix(e):
 t=np.eye(4);t[:3,3]=np.asarray(e['xyz_mm'])/1000;t[:3,:3]=Rotation.from_euler('xyz',e['rpy_deg'],degrees=True).as_matrix();return t

def transforms(layout):
 result={};pending=list(layout['entities'])
 while pending:
  count=len(pending)
  for e in pending[:]:
   if e['parent'] is None or e['parent'] in result:
    result[e['id']]=(result[e['parent']] if e['parent'] else np.eye(4))@matrix(e);pending.remove(e)
  if len(pending)==count:raise ValueError('Invalid parent cycle')
 return result

def validate(data,reference):
 if not isinstance(data,dict) or data.get('schema')!='ax4lab.layout.v1':raise ValueError('Invalid schema')
 expected={e['id']:e for e in reference['entities']};entities=data.get('entities')
 if not isinstance(entities,list) or len(entities)!=len(expected):raise ValueError('Invalid elements')
 seen=set();clean=copy.deepcopy(reference)
 source_desk=None
 for e in entities:
  if not isinstance(e,dict) or e.get('id') not in expected or e['id'] in seen:raise ValueError('Invalid element id')
  seen.add(e['id']);ref=expected[e['id']]
  if e['id']=='desk':source_desk=e
  if e.get('parent')!=ref['parent'] or e.get('asset')!=ref['asset']:raise ValueError('Immutable asset/parent')
  for key,limit in [('xyz_mm',10000),('rpy_deg',360)]:
   v=e.get(key)
   if not isinstance(v,list) or len(v)!=3 or any(isinstance(a,bool) or not isinstance(a,(float,int)) or not math.isfinite(a) or abs(a)>limit for a in v):raise ValueError('Invalid '+key)
  target=next(x for x in clean['entities'] if x['id']==e['id']);target['xyz_mm']=e['xyz_mm'].copy();target['rpy_deg']=e['rpy_deg']
  if e['asset']=='printer':
   state=e.get('state',{'bed_down_mm':260});q=state.get('bed_down_mm') if isinstance(state,dict) else None
   if isinstance(q,bool) or not isinstance(q,(float,int)) or not math.isfinite(q) or not 0<=q<=260:raise ValueError('Invalid bed_down_mm')
   target['state']={'bed_down_mm':q}
 if source_desk and 'equipment_offset_mm' in expected['desk']:
  from desk_geometry import NOMINAL_TOP_MM,calibrate_layout
  desk=next(e for e in clean['entities'] if e['id']=='desk')
  if 'top_mm' not in source_desk:
   desk.update(top_mm=NOMINAL_TOP_MM,equipment_offset_mm=0.)
  elif 'd555_z_correction_mm' in source_desk and 'equipment_offset_mm' not in source_desk:
   desk['equipment_offset_mm']=0.
  calibrate_layout(clean,expected['desk']['top_mm'],expected['desk']['equipment_offset_mm'])
 transforms(clean);return clean
