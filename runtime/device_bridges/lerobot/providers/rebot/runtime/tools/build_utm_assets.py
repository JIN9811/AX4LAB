#!/usr/bin/env python3
"""Convert the finalized local UTM into RViz COLLADA and MoveIt triangle meshes."""
import argparse
import hashlib
import gzip
import json
import shutil
from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT/'src/rebot_vr_mock/assets/qm100t'
NS='http://www.collada.org/2005/11/COLLADASchema'
E.register_namespace('',NS)


def node(parent,tag,**attrs):
    return E.SubElement(parent,'{'+NS+'}'+tag,**{k:str(v) for k,v in attrs.items()})


def floats(values):
    return ' '.join(format(float(x),'.7g') for x in values)


def collada(parts,path):
    root=E.Element('{'+NS+'}COLLADA',version='1.4.1')
    asset=node(root,'asset');node(asset,'created').text='2026-11-09T00:00:00Z'
    node(asset,'modified').text='2026-11-09T00:00:00Z'
    node(asset,'unit',name='meter',meter='1');node(asset,'up_axis').text='Z_UP'
    images=node(root,'library_images');effects=node(root,'library_effects')
    materials=node(root,'library_materials');geometries=node(root,'library_geometries')
    scenes=node(root,'library_visual_scenes');scene=node(scenes,'visual_scene',id='scene')
    for p in parts:
        name=p['name'];effect=node(effects,'effect',id=name+'-fx');profile=node(effect,'profile_COMMON')
        texture=p.get('texture')
        if texture:
            image=node(images,'image',id=name+'-img');node(image,'init_from').text='../'+texture
            surface=node(node(profile,'newparam',sid=name+'-surface'),'surface',type='2D')
            node(surface,'init_from').text=name+'-img'
            sampler=node(node(profile,'newparam',sid=name+'-sampler'),'sampler2D')
            node(sampler,'source').text=name+'-surface'
        shading=node(node(profile,'technique',sid='common'),'phong')
        rgba=[int(p['color'][i:i+2],16)/255 for i in (1,3,5)]+[1]
        node(node(shading,'ambient'),'color').text=floats([v*.3 for v in rgba[:3]]+[1])
        diffuse=node(shading,'diffuse')
        if texture:node(diffuse,'texture',texture=name+'-sampler',texcoord='UVSET0')
        else:node(diffuse,'color').text=floats(rgba)
        node(node(shading,'specular'),'color').text='0.18 0.18 0.18 1'
        node(node(shading,'shininess'),'float').text='24'
        material=node(materials,'material',id=name+'-mat');node(material,'instance_effect',url='#'+name+'-fx')
        mesh=node(node(geometries,'geometry',id=name+'-geometry',name=name),'mesh')
        channels=[('positions',p['vertices'],3,['X','Y','Z'])]
        if 'normals' in p:channels.append(('normals',p['normals'],3,['X','Y','Z']))
        if texture:channels.append(('uv',p['uv'],2,['S','T']))
        for key,data,stride,labels in channels:
            source=node(mesh,'source',id=name+'-'+key)
            node(source,'float_array',id=name+'-'+key+'-array',count=len(data)).text=floats(data)
            accessor=node(node(source,'technique_common'),'accessor',source='#'+name+'-'+key+'-array',count=len(data)//stride,stride=stride)
            for label in labels:node(accessor,'param',name=label,type='float')
        vertices=node(mesh,'vertices',id=name+'-vertices');node(vertices,'input',semantic='POSITION',source='#'+name+'-positions')
        triangles=node(mesh,'triangles',count=len(p['indices'])//3,material=name+'-symbol')
        node(triangles,'input',semantic='VERTEX',source='#'+name+'-vertices',offset=0)
        for offset,(key,_,_,_) in enumerate(channels[1:],1):
            attrs={'semantic':'NORMAL' if key=='normals' else 'TEXCOORD','source':'#'+name+'-'+key,'offset':offset}
            if key=='uv':attrs['set']=0
            node(triangles,'input',**attrs)
        node(triangles,'p').text=' '.join(str(i) for i in p['indices'] for _ in channels)
        instance=node(node(scene,'node',id=name,name=name),'instance_geometry',url='#'+name+'-geometry')
        bound=node(node(node(instance,'bind_material'),'technique_common'),'instance_material',symbol=name+'-symbol',target='#'+name+'-mat')
        if texture:node(bound,'bind_vertex_input',semantic='UVSET0',input_semantic='TEXCOORD',input_set=0)
    node(node(root,'scene'),'instance_visual_scene',url='#scene')
    E.ElementTree(root).write(path,encoding='utf-8',xml_declaration=True)


def build(source):
    data=json.loads((source/'scene.json').read_text())
    DEST.mkdir(parents=True,exist_ok=True)
    (DEST/'preview.json.gz').write_bytes(gzip.compress((source/'scene.json').read_bytes(),mtime=0))
    urdf=E.parse(source/'exports/utm.urdf').getroot()
    selected={p.get('name').removesuffix('_collision') for p in urdf.findall('.//collision')}
    arrays={};groups={}
    (DEST/'meshes').mkdir(parents=True,exist_ok=True)
    for group in data['groups']:
        parts=[p for p in data['parts'] if p['group']==group]
        collada(parts,DEST/'meshes'/f'{group}.dae')
        vertices=[];indices=[];offset=0
        for p in parts:
            if p['name'] not in selected and p['category']!='Bellows':continue
            v=np.asarray(p['vertices'],float).reshape(-1,3)
            v,inverse=np.unique(v,axis=0,return_inverse=True)
            f=inverse[np.asarray(p['indices'])].reshape(-1,3)
            vertices.append(v);indices.append(f+offset);offset+=len(v)
        arrays[group+'_vertices']=np.concatenate(vertices)
        arrays[group+'_triangles']=np.concatenate(indices).astype(np.int32)
        groups[group]={'visual':'meshes/'+group+'.dae','parts':len(parts),
                       'collision_triangles':len(arrays[group+'_triangles'])}
    np.savez_compressed(DEST/'collision.npz',**arrays)
    for name in ['indicator.png','loadcell.png']:
        (DEST/'textures').mkdir(exist_ok=True);shutil.copy2(source/'textures'/name,DEST/'textures'/name)
    shutil.copy2(source/'assets/emergency-stop/ATTRIBUTION.md',DEST/'ATTRIBUTION.md')
    shutil.copy2(source/'assets/emergency-stop/LICENSE-CC-BY-3.0.txt',DEST/'LICENSE-CC-BY-3.0.txt')
    metadata={'schema':'rebot.qm100t.assets.v1','units':'m','groups':groups,
        'kinematics':data['kinematics'],'source_scene_sha256':hashlib.sha256((source/'scene.json').read_bytes()).hexdigest(),
        'source':'Finalized photo reconstruction; 130 parts. No reference photographs redistributed.',
        'collision':'Original export collision-part selection, with exact surface meshes preserving fixture bores; plus four bellows.',
        'parts':[{'name':p['name'],'group':p['group']} for p in data['parts']]}
    (DEST/'model.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(json.dumps({g:row['collision_triangles'] for g,row in groups.items()}))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True)
    build(parser.parse_args().source)
