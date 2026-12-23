"""Persistent placement point and explicit CAD UP face; no execution side effects."""
import json
from pathlib import Path
import numpy as np
from .point_place import validate_point


def face_number(value):
    if isinstance(value,str) and value.strip() in ('1','2','3','4','5','6'):
        return int(value.strip())
    if type(value) is int and 1<=value<=6:return value
    raise ValueError('Face must be an integer from 1 to 6')


def load_target(path,default_face=None):
    p=Path(path)
    if not p.exists():return np.array([.45,0.,0.]),default_face
    data=json.loads(p.read_text())
    if isinstance(data,list):return validate_point(data),default_face
    if data.get('frame')!='world':raise ValueError('Expected world placement frame')
    face=data.get('up_face',default_face)
    return validate_point(data['xyz_m']),None if face is None else face_number(face)


def save_target(path,point,face):
    point=validate_point(point);face=None if face is None else face_number(face)
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps({'frame':'world','xyz_m':point.tolist(),'up_face':face},indent=2));tmp.replace(p)
