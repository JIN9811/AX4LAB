#!/usr/bin/env python3
"""Export the same URDF used by MoveIt as an articulated browser scene."""
import argparse
import gzip
import json
import shutil
from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as E
import numpy as np
from scipy.spatial.transform import Rotation
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.model import build_model
from rebot_vr_mock.workcell import load_workcell
from rebot_vr_mock.utm_scene import world_from_utm


def matrix(origin):
    t=np.eye(4)
    if origin is not None:
        t[:3,3]=np.fromstring(origin.get('xyz','0 0 0'),sep=' ')
        t[:3,:3]=Rotation.from_euler('xyz',np.fromstring(origin.get('rpy','0 0 0'),sep=' ')).as_matrix()
    return t.T.ravel().tolist()


def scene_data():
    xml,srdf=build_model(ROOT/'src/rebot_vr_mock/vendor',managed_grippers=True)
    root=E.fromstring(xml);sem=E.fromstring(srdf)
    materials={m.get('name'):m.find('color').get('rgba') for m in root.findall('material') if m.find('color') is not None}
    objects=[]
    for link in root.findall('link'):
        for i,v in enumerate(link.findall('visual')):
            geo=list(v.find('geometry'))[0];mat=v.find('material');color='0.65 0.67 0.68 1'
            if mat is not None:
                color=mat.find('color').get('rgba') if mat.find('color') is not None else materials.get(mat.get('name'),color)
            o={'name':link.get('name')+'_'+v.get('name',f'visual_{i}'),'link':link.get('name'),
               'kind':geo.tag,'transform':matrix(v.find('origin')),'color':np.fromstring(color,sep=' ').tolist()}
            if geo.tag=='box':o['size']=np.fromstring(geo.get('size'),sep=' ').tolist()
            elif geo.tag=='cylinder':o.update(radius=float(geo.get('radius')),length=float(geo.get('length')))
            elif geo.tag=='mesh':
                o['url']=geo.get('filename').replace('package://rebot_vr_mock/vendor/','robot/')
                o['scale']=np.fromstring(geo.get('scale','1 1 1'),sep=' ').tolist()
            else:raise ValueError(geo.tag)
            objects.append(o)
    joints=[];home={}
    for j in root.findall('joint'):
        axis=j.find('axis')
        joints.append({'name':j.get('name'),'type':j.get('type'),'parent':j.find('parent').get('link'),
            'child':j.find('child').get('link'),'transform':matrix(j.find('origin')),
            'axis':np.fromstring(axis.get('xyz') if axis is not None else '1 0 0',sep=' ').tolist()})
        if j.get('type')!='fixed':home[j.get('name')]=0.
    for side in ('left','right'):
        for j in sem.find(f"group_state[@name='home'][@group='{side}_arm']"):
            home[j.get('name')]=float(j.get('value'))
    config=load_workcell();base=world_from_utm(config)
    return {'schema':'rebot.workcell.preview.v2','objects':objects,'utm_base':base.T.ravel().tolist(),
            'config':config,'robot':{'links':[l.get('name') for l in root.findall('link')],'joints':joints,'home':home}}


def write_description(directory):
    """Refresh the generated JSON atomically while a viewer may be reading it."""
    description = json.dumps(scene_data(), separators=(',', ':'), allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=directory, mode='w', delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(description)
            f.flush()
            tmp.chmod(0o644)
            tmp.replace(directory / 'workcell.json')
        finally:
            tmp.unlink(missing_ok=True)


def link_asset(dest,target):
    target=target.resolve()
    if dest.is_symlink():
        if dest.resolve()==target:return
        dest.unlink()
    elif dest.exists():
        raise FileExistsError('Preserving existing asset directory: '+str(dest))
    dest.symlink_to(target,target_is_directory=True)


def export_assets(output, utm_source=None):
    output.mkdir(parents=True,exist_ok=True)
    write_description(output)
    bundle=ROOT/'src/rebot_vr_mock/assets/qm100t'
    if utm_source:
        (output/'utm.json.gz').write_bytes(gzip.compress((utm_source/'scene.json').read_bytes(),mtime=0))
    else:shutil.copy2(bundle/'preview.json.gz',output/'utm.json.gz')
    for name,target in [('vendor',ROOT/'src/rebot_vr_mock/web/workcell/vendor'),('textures',utm_source/'textures' if utm_source else bundle/'textures'),('robot',ROOT/'src/rebot_vr_mock/vendor')]:
        dest=output/name
        link_asset(dest,target)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,default=ROOT/'.runtime/workcell-preview')
    p.add_argument('--utm-source',type=Path,help='Optional updated canonical QM model')
    a=p.parse_args()
    export_assets(a.output, a.utm_source)
    print('Articulated workcell exported to',a.output)

if __name__=='__main__':main()
