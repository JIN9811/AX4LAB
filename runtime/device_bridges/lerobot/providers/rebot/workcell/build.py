#!/usr/bin/env python3
"""Build static arrangement assets from existing models, no hardware access."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import copy,gzip,hashlib,json,math,sys,shutil
from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np
from scipy.spatial.transform import Rotation

import trimesh
from layout import ROOT,transforms
from desk_geometry import (APRON_CENTER_MM, APRON_HEIGHT_MM, EQUIPMENT_MOUNT_MM,
                           EQUIPMENT_OFFSET_MM, FLOOR_MM, TOP_MM, desk_vertices)
W=WORK_ROOT.parent;VR=RUNTIME_ROOT;PR=MODEL_ROOT/'bambu-x2d-combo-model';DESK=MODEL_ROOT/'2s-living-desk-1600'
sys.path.insert(0,str(VR/'tools'));sys.path.insert(0,str(VR/'src/rebot_vr_mock'))
from export_workcell_preview import scene_data
from rebot_vr_mock.model import build_model
from rebot_vr_mock.desk_clearance import desk_front_vertices
from rebot_vr_mock.utm_scene import UTMSceneModel
assets={}
def color(c):
 if isinstance(c,str):return c
 return '#'+''.join(f'{round(max(0,min(1,v))*255):02x}' for v in c[:3])
def add(asset,name,v,f,c='#aaaaaa',tf=None,collision=False,**kw):
 a=assets.setdefault(asset,{'parts':[],'collisions':[]});v=np.asarray(v,float);f=np.asarray(f,int)
 if tf is not None:v=v@tf[:3,:3].T+tf[:3,3]
 if collision and (asset,name) in {('desk','tabletop'),('foamboard','foamboard_front')}:
  v=desk_front_vertices(asset,v,f)
 item={'name':name,'vertices':v,'faces':f,'color':color(c),'roughness':kw.get('roughness',.45),'metallic':kw.get('metallic',0.)}
 for k in ['opacity','transmission','ior','thickness_m','glass_color','group','link']:
  if k in kw:item[k]=kw[k]
 if 'normals' in kw:
  n=np.asarray(kw['normals']);item['normals']=n@tf[:3,:3].T if tf is not None else n
 a['collisions' if collision else 'parts'].append(item)
def box(asset,name,size,center,c,collision_size=None):
 m=trimesh.creation.box(size);m.apply_translation(center);add(asset,name,m.vertices,m.faces,c)
 if collision_size is not None:
  m=trimesh.creation.box(collision_size);m.apply_translation(center)
 add(asset,name,m.vertices,m.faces,c,collision=True)
def elem(id,label,asset,xyz,rpy=(0,0,0),parent=None,source='existing_model'):
 return dict(id=id,label=label,asset=asset,parent=parent,xyz_mm=list(xyz),rpy_deg=list(rpy),source=source)
sc=scene_data();home=sc['robot']['home'];fk={'world':np.eye(4)};pending=list(sc['robot']['joints'])
while pending:
 for j in pending[:]:
  if j['parent'] not in fk:continue
  t=np.array(j['transform']).reshape(4,4).T;q=home.get(j['name'],0);motion=np.eye(4)
  if j['type']=='revolute':motion[:3,:3]=Rotation.from_rotvec(np.array(j['axis'])*q).as_matrix()
  if j['type']=='prismatic':motion[:3,3]=np.array(j['axis'])*q
  fk[j['child']]=fk[j['parent']]@t@motion;pending.remove(j)
# Two arm roots retain the approved mount orientation. Other bodies stay bench-local.
bases={s:fk[s+'_base_link'] for s in ['left','right']}
def classify(link):return next((s+'_arm' for s in bases if link.startswith(s+'_')),'bench')
def geometry(g):
 if g.tag=='box':return trimesh.creation.box(np.fromstring(g.get('size'),sep=' '))
 if g.tag=='cylinder':return trimesh.creation.cylinder(float(g.get('radius')),float(g.get('length')),sections=48)
 if g.tag=='sphere':return trimesh.creation.icosphere(subdivisions=2,radius=float(g.get('radius')))
 path=g.get('filename').replace('package://rebot_vr_mock/',str(VR/'src/rebot_vr_mock')+'/')
 m=trimesh.load(path,force='mesh');m.apply_scale(np.fromstring(g.get('scale','1 1 1'),sep=' '));return m
xml,srdf=build_model(VR/'src/rebot_vr_mock/vendor',managed_grippers=True);robot=E.fromstring(xml)
materials={e.get('name'):e.find('color').get('rgba') for e in robot.findall('material') if e.find('color') is not None}
for link in robot.findall('link'):
 ln=link.get('name')
 if ln=='workcell_floor':continue
 a=classify(ln);base=np.linalg.inv(bases[a[:a.index('_')]]) if a!='bench' else np.eye(4)
 for kind in ['visual','collision']:
  for i,v in enumerate(link.findall(kind)):
   m=geometry(list(v.find('geometry'))[0]);t=np.eye(4);org=v.find('origin')
   if org is not None:t[:3,3]=np.fromstring(org.get('xyz','0 0 0'),sep=' ');t[:3,:3]=Rotation.from_euler('xyz',np.fromstring(org.get('rpy','0 0 0'),sep=' ')).as_matrix()
   mat=v.find('material');c=[.65,.67,.68]
   if mat is not None:
    col=mat.find('color');rgba=col.get('rgba') if col is not None else materials.get(mat.get('name'),'0.65 0.67 0.68 1');c=np.fromstring(rgba,sep=' ')[:3]
   add(a,ln+'_'+str(i),m.vertices,m.faces,c,base@fk[ln]@t,collision=kind=='collision')
# Fit the assembly without changing the original desk product model.
d=json.loads((DESK/'scene.json').read_text())
for kind in ['parts','collisions']:
 for p in d[kind]:
  v=desk_vertices(p['name'],p['vertices'],d['anchors']['tabletop'][2])
  add('desk',p['name'],v,p['faces'],p.get('color','#eeeeee'),collision=kind=='collisions',roughness=p.get('roughness',.4),group=p.get('group',''))
# Printer defaults reflect photos: door removed, bed low. Common source reused twice.
sys.path.insert(0,str(PR));from runtime import EquipmentState
printer_state=EquipmentState(PR);printer_state.update(bed_down_mm=260);printer_state.configure(door_installed=False);pt=printer_state.transforms()
pd=json.loads((PR/'scene.json').read_text())
for kind in ['parts','collisions']:
 for p in pd[kind]:
  if p['link']=='door':continue
  if p.get('type')=='box':m=trimesh.creation.box(p['size']);m.apply_translation(p['center']);v,f=m.vertices,m.faces
  else:v,f=p['vertices'],p['faces']
  kwargs={k:p[k] for k in ['normals','opacity','transmission','ior','thickness_m','glass_color','roughness','metallic'] if k in p}
  add('printer',p['name'],v,f,p.get('color','#aaaaaa'),pt[p['link']],collision=kind=='collisions',link=p['link'],**kwargs)
del pd
# Reuse exact previously-created CAS mesh; no replacement geometry.
scale=VR/'assets/cas_mwii_plus_300';sd=np.load(scale/'preview_mesh.npz')
for i in range(len(sd.files)//3):add('scale',f'CAS_{i:02d}',sd[f'{i}_v'],sd[f'{i}_f'],sd[f'{i}_color'])
# Existing conservative scale body + exact pan cylinder from scale_scene convention.
m=trimesh.creation.box([.27,.19,.074]);m.apply_translation([0,0,.037]);add('scale','body',m.vertices,m.faces,collision=True)
m=trimesh.creation.cylinder(.065,.009,sections=64);m.apply_translation([.043,0,.0785]);add('scale','pan',m.vertices,m.faces,collision=True)
# Existing UTM visual and collision data, at the retained configured gap.
u=json.loads(gzip.decompress((VR/'src/rebot_vr_mock/assets/qm100t/preview.json.gz').read_bytes()));um=UTMSceneModel();utf={k:np.linalg.inv(um.base)@v for k,v in um.transforms(sc['config']['utm']['gap_mm']).items()}
for p in u['parts']:
 tf=np.eye(4);g=u['groups'][p['group']];tf[:3,3]=g['translation'];tf[:3,:3]=np.diag(g['scale'])
 # UTM model transforms returns group-local placements for current gap.
 if p['group'] in utf:tf=utf[p['group']]
 add('utm',p['name'],np.asarray(p['vertices']).reshape(-1,3),np.asarray(p['indices']).reshape(-1,3),p['color'],tf,roughness=p.get('roughness',.5),metallic=p.get('metallic',0))
for name,tf in utf.items():
 k=name+'_vertices'
 # collision.npz uses per-group keys discovered by model helper below.
 for suffix in ['_vertices','_v']:
  if name+suffix in um.meshes.files:
   fkey=name+('_triangles' if suffix=='_vertices' else '_f');add('utm',name,um.meshes[name+suffix],um.meshes[fkey],'#888888',tf,collision=True);break
# Foamboard is the photographed vertical front apron: thickness measured,
# height/depth extent photograph-derived; separate editable element.
box('foamboard','foamboard_front',[.005,.9,APRON_HEIGHT_MM/1000],[0,0,0],'#f4f3ed',collision_size=[.010,.9,APRON_HEIGHT_MM/1000])
# Placement coordinates: world Z=wood table top, +X away from UTM.
layout=dict(schema='ax4lab.layout.v1',revision=1,frame='wood_table_surface',units='mm/degrees',placement_calibrated=False,
 notes=['Desk near edge X=900-350=550 mm, measured user constraint.', 'Desk Y=-300 mm is D555 corner estimate; printer/scale poses are provisional.', 'Desk height follows left fingertip contact. D555 heights are support-relative.', 'The 5 mm foamboard spans from the bench to the underside of the desktop.'],entities=[])
es=layout['entities'];es.append(elem('bench','로봇 작업대','bench',[0,0,0]))
for side in bases:
 b=bases[side];es.append(elem(side+'_arm',('왼팔' if side=='left' else '오른팔'),'left_arm' if side=='left' else 'right_arm',b[:3,3]*1000,Rotation.from_matrix(b[:3,:3]).as_euler('xyz',degrees=True),parent='bench'))
es.append(elem('utm','UTM · QM100T','utm',um.base[:3,3]*1000,Rotation.from_matrix(um.base[:3,:3]).as_euler('xyz',degrees=True)))
es.append(dict(elem('desk','책상 · 1600','desk',[850,-300,FLOOR_MM],[0,0,-90],source='user_dimensions_and_D555'),
               top_mm=TOP_MM,equipment_offset_mm=EQUIPMENT_OFFSET_MM))
# Desk-local x points world -Y; desk-local y points world +X.
es.append(elem('printer_left','X2D · 왼쪽','printer',[-620,0,EQUIPMENT_MOUNT_MM],parent='desk',source='D555_estimate'))
es.append(elem('printer_right','X2D · 오른쪽','printer',[40,0,EQUIPMENT_MOUNT_MM],parent='desk',source='D555_estimate'))
es.append(elem('scale','저울 · CAS','scale',[-310,-218,EQUIPMENT_MOUNT_MM],[0,0,90],parent='desk',source='D555_pan_centre_minus_existing43mm_offset'))
es.append(elem('foamboard','폼보드 · 5mm','foamboard',[-300,-302.5,APRON_CENTER_MM],[0,0,90],parent='desk',source='user_thickness_photo_extent'))
STATE_ROOT.mkdir(parents=True,exist_ok=True)
(STATE_ROOT/'evidence').mkdir(exist_ok=True)
(STATE_ROOT/'layout.initial.json').write_text(json.dumps(layout,ensure_ascii=False,indent=2))
if not (STATE_ROOT/'layout.json').exists():(STATE_ROOT/'layout.json').write_text(json.dumps(layout,ensure_ascii=False,indent=2))
# Typed-array binary avoids parsing a130MB printer JSON twice in the browser.
manifest={}
for name,a in assets.items():
 raw=bytearray();spec={'parts':[],'collisions':[]}
 for kind in ['parts','collisions']:
  for p in a[kind]:
   row={k:v for k,v in p.items() if k not in ['vertices','faces','normals']}
   for key,dtype in [('vertices','<f4'),('faces','<u4'),('normals','<f4')]:
    if key not in p:continue
    arr=np.asarray(p[key],dtype=dtype);raw.extend(b'\0'*((-len(raw))%4));row[key]=dict(offset=len(raw),count=arr.size);raw.extend(arr.tobytes())
   spec[kind].append(row)
 b=np.vstack([p['vertices'] for p in a['parts']]);spec['bounds']=[b.min(0).tolist(),b.max(0).tolist()]
 (ROOT/'assets'/f'{name}.bin').write_bytes(raw);(ROOT/'assets'/f'{name}.json').write_text(json.dumps(spec,separators=(',',':')))
 manifest[name]={'parts':len(a['parts']),'collisions':len(a['collisions']),'bytes':len(raw)}
(ROOT/'assets/manifest.json').write_text(json.dumps(manifest,indent=2))
# Source links are local assembly dependencies; individual product assets remain separate.
for name,path in [('desk',DESK),('printer',PR),('utm',MODEL_ROOT/'utm-model'),('scale',scale),('vr',VR)]:
 dest=ROOT/'sources'/name;dest.parent.mkdir(exist_ok=True)
 if not dest.exists():dest.symlink_to(path.resolve(),target_is_directory=True)
(STATE_ROOT/'evidence/source_hashes.json').write_text(json.dumps({str(p.relative_to(ROOT.parent)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [DESK/'scene.json',PR/'revision.json',scale/'preview_mesh.npz',VR/'src/rebot_vr_mock/config/workcell.json']},indent=2))
print(json.dumps(manifest,indent=2))

# Shared browser/Isaac live-state metadata follows the same model build.
import prepare_live
from prepare_grippers import prepare
prepare()

# Only the read-only Virtual Lab consumes the optional display cache.
from build_display import refresh_display
refresh_display(ROOT / "assets")
