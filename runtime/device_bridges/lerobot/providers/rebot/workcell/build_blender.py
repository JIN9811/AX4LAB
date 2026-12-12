#!/usr/bin/env python3
"""Editable metre-scale desk and assembly, derived from common mesh/placement data."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json,math,sys
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector,Euler
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from utm_geometry import group_z_transform

def clear():
 bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
 for c in list(bpy.data.collections):
  if c.users==0:bpy.data.collections.remove(c)
 scene=bpy.context.scene;scene.unit_settings.system='METRIC';scene.unit_settings.length_unit='MILLIMETERS';scene.unit_settings.scale_length=1;return scene

def load(name):
 d=json.loads((ROOT/'assets'/f'{name}.json').read_text());raw=(ROOT/'assets'/f'{name}.bin').read_bytes();result={}
 if name in ('left_arm','right_arm'):
  from gripper_export import export_parts
  fingers=export_parts(name.split('_')[0]);d['parts'].extend(fingers);d['collisions'].extend(fingers)
 for kind in ['parts','collisions']:
  result[kind]=[]
  for i,p in enumerate(d[kind]):
   def array(k,dt):a=p[k];return np.asarray(a,dtype=dt) if isinstance(a,np.ndarray) else np.frombuffer(raw,dtype=dt,count=a['count'],offset=a['offset']).reshape(-1,3)
   v=array('vertices','<f4');f=array('faces','<u4');m=bpy.data.meshes.new(f'{name}_{kind}_{i}');m.from_pydata(v.tolist(),[],f.tolist());m.update()
   if 'normals' in p:
    m.use_auto_smooth=True
    for face in m.polygons:face.use_smooth=True
    m.normals_split_custom_set_from_vertices(array('normals','<f4').tolist())
   else:
    m.use_auto_smooth=True;m.auto_smooth_angle=math.radians(35)
    for face in m.polygons:face.use_smooth=True
   mat=bpy.data.materials.new(f'{name}_{kind}_{i}');mat.use_nodes=True;s=mat.node_tree.nodes.get('Principled BSDF');rgb=[int(p['color'][i:i+2],16)/255 for i in (1,3,5)];linear=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in rgb];s.inputs['Base Color'].default_value=(*linear,1);s.inputs['Roughness'].default_value=p['roughness'];s.inputs['Metallic'].default_value=p['metallic']
   if p.get('transmission'):s.inputs['Transmission Weight'].default_value=p['transmission'];s.inputs['IOR'].default_value=p['ior']
   m.materials.append(mat);result[kind].append((p['name'],m,p.get('link',''),p.get('group','')))
 return result

def instance(name,asset,parent=None):
 frame=bpy.data.objects.new(name,None);bpy.context.scene.collection.objects.link(frame);frame.parent=parent;frame.empty_display_type='PLAIN_AXES';frame.empty_display_size=.1
 for kind,parts in asset.items():
  for label,mesh,link,group in parts:
   o=bpy.data.objects.new(name+'/'+label,mesh);bpy.context.scene.collection.objects.link(o);o.parent=frame;o['source_link']=link
   if group:o['source_group']=group
   if kind=='collisions':o.hide_render=True;o.hide_set(True);o.display_type='WIRE';o['collision_only']=True
 return frame

def studio(center,position,ground):
 scene=bpy.context.scene;bpy.ops.object.camera_add(location=position);cam=bpy.context.object;cam.name='Studio camera';cam.rotation_euler=(Vector(center)-cam.location).to_track_quat('-Z','Y').to_euler();cam.data.lens=50;scene.camera=cam
 for label,pos,energy,size in [('Key',(-2,-3,4),450,4),('Fill',(2,1,3),200,3)]:
  bpy.ops.object.light_add(type='AREA',location=pos);o=bpy.context.object;o.name=label;o.data.energy=energy;o.data.shape='DISK';o.data.size=size;o.rotation_euler=(Vector(center)-o.location).to_track_quat('-Z','Y').to_euler()
 bpy.ops.mesh.primitive_plane_add(size=200,location=(0,0,ground-.001));plane=bpy.context.object;plane.name='Studio floor (not collision)';mat=bpy.data.materials.new('Studio floor');mat.diffuse_color=(.55,.59,.56,1);plane.data.materials.append(mat)
 scene.world.color=(.25,.25,.25);scene.render.engine='CYCLES';scene.cycles.samples=24;scene.cycles.use_denoising=False;scene.render.resolution_x=1000;scene.render.resolution_y=750;scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
 scene.view_settings.view_transform='AgX'
 for screen in bpy.data.screens:
  for area in screen.areas:
   if area.type=='VIEW_3D':area.spaces.active.region_3d.view_perspective='CAMERA'
 return scene
scene=clear();desk=load('desk');instance('Desk1600',desk);scene=studio((0,0,.38),(2.25,-2.7,1.7),0)
path=MODEL_ROOT/'2s-living-desk-1600';bpy.ops.wm.save_as_mainfile(filepath=str(path/'exports/desk_1600.blend'));scene.render.filepath=str(path/'previews/desk.png');bpy.ops.render.render(write_still=True)
if '--desk-only' not in sys.argv:
 scene=clear();layout=json.loads((STATE_ROOT/'layout.json').read_text());assets={};frames={}
 kin=json.loads((ROOT/'assets/utm-kinematics.json').read_text())
 for e in layout['entities']:
  if e['asset'] not in assets:assets[e['asset']]=load(e['asset'])
  f=instance(e['id'],assets[e['asset']],frames.get(e['parent']));f.location=[v/1000 for v in e['xyz_mm']];f.rotation_mode='ZYX';f.rotation_euler=Euler([math.radians(v) for v in e['rpy_deg']],'ZYX');f['label']=e['label'];f['pose_source']=e['source'];frames[e['id']]=f
  for o in f.children:
   if o.get('source_link')=='bed_z':o.location.z=(260-e.get('state',{}).get('bed_down_mm',260))/1000
   if e['asset']=='utm':o.location.z,o.scale.z=group_z_transform(kin,kin['calibrated_gap_mm'],o['source_group'])
 scene=studio((.15,-.25,.35),(-3,-4,2.9),-.565);scene['placement_calibrated']=False;scene['hardware_connected']=False
 bpy.ops.wm.save_as_mainfile(filepath=str(ROOT/'exports/workcell.blend'))
print('BLENDER_COMPLETE',flush=True)
