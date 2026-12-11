"""Cache ROS visual meshes and collision arrays from the shared asset source."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json,sys,hashlib
from pathlib import Path
import numpy as np
from export import read_asset
from layout import ROOT
import xml.etree.ElementTree as E
VR=RUNTIME_ROOT
OUT=VR/'assets/ax4lab-scene'
sys.path.insert(0,str(WORK_ROOT/'workcell-environment-20261129/deps'))
import fast_simplification
sys.path.insert(0,str(WORK_ROOT/'utm-emergency-asset/deps'))
import trimesh

def compact(p):
    v,f=p['vertices'],p['faces']
    # Fine closed surfaces are conservative obstacles, not traversable openings.
    if any(token in p['name'] for token in ('leadscrew','grille_bars','vent_bars','outlet_ribs','head_rear_cover','extruder_housing','hotend_sock')):
        mesh=trimesh.creation.box(v.max(0)-v.min(0));mesh.apply_translation((v.max(0)+v.min(0))/2);return mesh.vertices,mesh.faces
    if len(f)>1800:
        v2,f2=fast_simplification.simplify(v.astype(float),f.astype('int32'),target_count=1800,agg=3.)
        # Reject decimation if it shrinks the part's measured envelope by >0.1mm.
        if max(np.max(np.abs(v2.min(0)-v.min(0))),np.max(np.abs(v2.max(0)-v.max(0))))<=.0001:
            return v2,f2
    return v,f

def dae(path,parts):
    root=E.Element('COLLADA',xmlns='http://www.collada.org/2005/11/COLLADASchema',version='1.4.1')
    a=E.SubElement(root,'asset');E.SubElement(a,'unit',name='meter',meter='1');E.SubElement(a,'up_axis').text='Z_UP'
    effects=E.SubElement(root,'library_effects');materials=E.SubElement(root,'library_materials');geoms=E.SubElement(root,'library_geometries')
    scenes=E.SubElement(root,'library_visual_scenes');scene=E.SubElement(scenes,'visual_scene',id='Scene',name='Scene')
    # One geometry per color avoids hundreds of Ogre sub-entities.
    groups={}
    for p in parts:groups.setdefault((p['color'],p.get('opacity',1)),[]).append(p)
    for i,((color,opacity),pieces) in enumerate(groups.items()):
        vertices=[];faces=[];n=0
        for p in pieces:vertices.append(p['vertices']);faces.append(p['faces']+n);n+=len(p['vertices'])
        v=np.vstack(vertices);f=np.vstack(faces);gid=f'g{i}';mid=f'm{i}'
        effect=E.SubElement(effects,'effect',id=mid+'fx');tech=E.SubElement(E.SubElement(effect,'profile_COMMON'),'technique',sid='common');shader=E.SubElement(tech,'lambert')
        rgba=[int(color[k:k+2],16)/255 for k in (1,3,5)]+[opacity]
        E.SubElement(E.SubElement(shader,'diffuse'),'color').text=' '.join(map(str,rgba))
        if opacity<1:E.SubElement(E.SubElement(shader,'transparency'),'float').text=str(opacity)
        mat=E.SubElement(materials,'material',id=mid,name=mid);E.SubElement(mat,'instance_effect',url='#'+mid+'fx')
        mesh=E.SubElement(E.SubElement(geoms,'geometry',id=gid,name=gid),'mesh')
        src=E.SubElement(mesh,'source',id=gid+'pos');arr=E.SubElement(src,'float_array',id=gid+'arr',count=str(v.size));arr.text=' '.join(f'{x:.7g}' for x in v.ravel())
        acc=E.SubElement(E.SubElement(src,'technique_common'),'accessor',source='#'+gid+'arr',count=str(len(v)),stride='3')
        for axis in 'XYZ':E.SubElement(acc,'param',name=axis,type='float')
        verts=E.SubElement(mesh,'vertices',id=gid+'v');E.SubElement(verts,'input',semantic='POSITION',source='#'+gid+'pos')
        tris=E.SubElement(mesh,'triangles',material=mid,count=str(len(f)));E.SubElement(tris,'input',semantic='VERTEX',source='#'+gid+'v',offset='0');E.SubElement(tris,'p').text=' '.join(map(str,f.ravel()))
        node=E.SubElement(scene,'node',id=gid+'node');inst=E.SubElement(node,'instance_geometry',url='#'+gid)
        E.SubElement(E.SubElement(E.SubElement(inst,'bind_material'),'technique_common'),'instance_material',symbol=mid,target='#'+mid)
    E.SubElement(E.SubElement(root,'scene'),'instance_visual_scene',url='#Scene')
    E.ElementTree(root).write(path,encoding='utf-8',xml_declaration=True)

def prepare(names=None):
    OUT.mkdir(parents=True,exist_ok=True)
    index_path=OUT/'index.json'
    index=json.loads(index_path.read_text()) if names is not None and index_path.exists() else {}
    for asset in ('desk','printer','foamboard'):
        if names is not None and asset not in names:
            continue
        a=read_asset(asset);index[asset]=[]
        # RViz caches meshes by URI. A changed shape needs a new URI even
        # when its equipment pose stays the same.
        revision=hashlib.sha256((ROOT/'assets'/(asset+'.bin')).read_bytes()).hexdigest()[:12]
        for group in ('fixed','bed_z') if asset=='printer' else ('fixed',):
            pick=lambda p:(p.get('link')=='bed_z')==(group=='bed_z')
            vis=[p for p in a['parts'] if pick(p)];coll=[p for p in a['collisions'] if pick(p)]
            key=asset+'_'+group+'_'+revision;dae(OUT/(key+'.dae'),vis)
            vertices=[];faces=[];n=0
            for p in coll:
                v,f=compact(p);vertices.append(v);faces.append(f+n);n+=len(v)
            np.savez_compressed(OUT/(key+'.npz'),vertices=np.vstack(vertices),faces=np.vstack(faces))
            index[asset].append({'group':group,'key':key,'vertices':n,'triangles':sum(len(f) for f in faces)})
        print(asset,index[asset],flush=True)
    tmp=index_path.with_suffix('.tmp')
    tmp.write_text(json.dumps(index,indent=2))
    tmp.replace(index_path)
if __name__=='__main__':
    prepare()
    import prepare_live
