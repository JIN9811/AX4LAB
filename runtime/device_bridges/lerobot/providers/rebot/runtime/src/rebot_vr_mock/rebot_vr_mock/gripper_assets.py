"""Shared gripper asset catalog and atomic per-arm selection; no hardware IO."""
from functools import lru_cache
import fcntl
import json
import os
from pathlib import Path
import tempfile
import xml.etree.ElementTree as E
import numpy as np
from .workcell import data_root

ARMS=('left','right')
KINDS=('hard','soft')
ASSET_IDS=frozenset(f'{arm}_gripper_{jaw}_asset' for arm in ARMS for jaw in ARMS)


def payload_attachments(state):
    """Robot tooling is not a specimen held by the gripper."""
    return [a for a in state.attached_collision_objects if a.object.id not in ASSET_IDS]


def replace_payload(state,objects):
    state.attached_collision_objects=[a for a in state.attached_collision_objects if a.object.id in ASSET_IDS]+list(objects)
    return state


def contact_names(sides,*,fingers_only=False):
    suffixes=('_gripper_left','_gripper_right','_gripper_left_asset','_gripper_right_asset')
    if not fingers_only:suffixes=('_gripper_end','_tcp')+suffixes
    return [side+suffix for side in sides for suffix in suffixes]


def config_path():
    if os.environ.get('REBOT_GRIPPER_CONFIG'):
        return Path(os.environ['REBOT_GRIPPER_CONFIG'])
    root=Path(__file__).resolve().parents[3]
    return root/'config/gripper-assets.json' if (root/'tools').is_dir() else Path.home()/'.config/rebot/gripper-assets.json'


class AssetConfig:
    def __init__(self,path=None):self.path=Path(path) if path is not None else config_path()

    def read(self):
        if not self.path.exists():return {'schema':'rebot.gripper-assets.v1','arms':dict.fromkeys(ARMS,'hard')}
        data=json.loads(self.path.read_text())
        if (data.get('schema')!='rebot.gripper-assets.v1' or set(data.get('arms',{}))!=set(ARMS)
                or any(v not in KINDS for v in data['arms'].values())):
            raise ValueError('Invalid gripper asset config')
        return data

    def select(self,arm,kind):
        if arm not in ARMS or kind not in KINDS:raise ValueError('Expected arm left/right and asset hard/soft')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            data=self.read();data['arms'][arm]=kind
            temporary=None
            try:
                with tempfile.NamedTemporaryFile(mode='w',dir=self.path.parent,delete=False) as out:
                    temporary=Path(out.name);json.dump(data,out,indent=2);out.write('\n');out.flush();os.fsync(out.fileno())
                temporary.replace(self.path)
            finally:
                if temporary is not None:temporary.unlink(missing_ok=True)
        return data


def parts(kind,jaw):
    if kind not in KINDS or jaw not in ARMS:raise ValueError('Invalid gripper asset')
    if kind=='hard':return [{'mesh':f'RS/meshes/visual/pla_{jaw}.STL','color':[.08,.08,.08,1.]}]
    return [{'mesh':f'SoftGripper/meshes/{part}_{jaw}.stl','color':color}
            for part,color in [('mount',[.08,.08,.08,1.]),('finger',[.18,.18,.18,1.])]]


@lru_cache(maxsize=8)
def collision_mesh(kind,jaw):
    vertices=[];triangles=[];offset=0
    for p in parts(kind,jaw):
        data=(data_root()/'vendor'/p['mesh']).read_bytes()
        count=int.from_bytes(data[80:84],'little')
        if len(data)!=84+count*50:raise ValueError('Expected binary STL')
        faces=np.ndarray((count,3,3),dtype='<f4',buffer=data,offset=96,strides=(50,12,4)).copy()
        v,inverse=np.unique(faces.reshape(-1,3),axis=0,return_inverse=True)
        vertices.append(v.astype(float));triangles.append(inverse.reshape(-1,3)+offset);offset+=len(v)
    return np.concatenate(vertices),np.concatenate(triangles)


def managed_model(root):
    """Keep metal carriages in URDF; managed assets own removable plastic only."""
    for arm in ARMS:
        for jaw in ARMS:
            link=root.find(f"link[@name='{arm}_gripper_{jaw}']")
            for visual in list(link.findall('visual')):
                mesh=visual.find('geometry/mesh')
                if mesh is not None and mesh.get('filename','').endswith(f'pla_{jaw}.STL'):link.remove(visual)
            for collision in list(link.findall('collision')):link.remove(collision)
            metal=link.find('visual/geometry/mesh').get('filename')
            col=E.SubElement(link,'collision',name='asset_carriage')
            E.SubElement(E.SubElement(col,'geometry'),'mesh',filename=metal)
