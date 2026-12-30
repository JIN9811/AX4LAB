#!/usr/bin/env python3
"""Export the saved arrangement as USD and fixed-snapshot URDF; no publication."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json,sys,struct,os,math
from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np
from layout import ROOT,transforms
from bed_calibration import bed_offset_m
from utm_geometry import group_z_transform
sys.path.insert(0,str(WORK_ROOT/'usd-model-deps'))
from pxr import Usd,UsdGeom,UsdShade,UsdPhysics,Gf,Sdf

def read_asset(name):
 meta=json.loads((ROOT/'assets'/f'{name}.json').read_text());raw=(ROOT/'assets'/f'{name}.bin').read_bytes()
 for kind in ['parts','collisions']:
  for p in meta[kind]:
   for k,dt in [('vertices','<f4'),('faces','<u4'),('normals','<f4')]:
    if k in p:d=p[k];p[k]=np.frombuffer(raw,dtype=dt,count=d['count'],offset=d['offset']).reshape(-1,3)
 if name in ('desk','foamboard'):
  from src.rebot_vr_mock.rebot_vr_mock.desk_clearance import desk_front_vertices
  for p in meta['collisions']:
   if p['name'] in ('tabletop','foamboard_front'):
    p['vertices']=desk_front_vertices(name,p['vertices'],p['faces'])
 if name in ('left_arm','right_arm'):
  from gripper_export import export_parts
  fingers=export_parts(name.split('_')[0]);meta['parts'].extend(fingers);meta['collisions'].extend(fingers)
 return meta

def linear(c):
 a=[int(c[i:i+2],16)/255 for i in (1,3,5)];return [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in a]

def stl(path,p):
 v=p['vertices'][p['faces']];n=np.cross(v[:,1]-v[:,0],v[:,2]-v[:,0]);n/=np.maximum(np.linalg.norm(n,axis=1)[:,None],1e-15)
 rec=np.zeros(len(v),dtype=[('n','<f4',(3,)),('v','<f4',(3,3)),('attr','<u2')]);rec['n']=n;rec['v']=v
 path.write_bytes(b'AX4LAB metres'.ljust(80,b'\0')+struct.pack('<I',len(v))+rec.tobytes())

def prepare_assets(names=None):
 out=ROOT/'exports/assets';out.mkdir(exist_ok=True)
 for name in json.loads((ROOT/'assets/manifest.json').read_text()):
  if names is not None and name not in names:continue
  print('Export asset',name,flush=True);a=read_asset(name);folder=out/name;folder.mkdir(exist_ok=True)
  stage=Usd.Stage.CreateNew(str(folder/'model.usdc'));UsdGeom.SetStageMetersPerUnit(stage,1);UsdGeom.SetStageUpAxis(stage,'Z');r=UsdGeom.Xform.Define(stage,'/Asset');stage.SetDefaultPrim(r.GetPrim())
  record={'parts':[],'collisions':[]}
  for kind in ['parts','collisions']:
   for i,p in enumerate(a[kind]):
    safe=f'{kind}_{i:04d}';path=f'/Asset/{kind}/{safe}';m=UsdGeom.Mesh.Define(stage,path)
    m.CreatePointsAttr(p['vertices'].tolist());m.CreateFaceVertexCountsAttr([3]*len(p['faces']));m.CreateFaceVertexIndicesAttr(p['faces'].ravel().tolist());m.CreateSubdivisionSchemeAttr('none');m.CreateDoubleSidedAttr(True)
    if kind=='collisions':
     m.CreatePurposeAttr('guide');m.CreateVisibilityAttr('invisible');UsdPhysics.CollisionAPI.Apply(m.GetPrim()).CreateCollisionEnabledAttr(True);UsdPhysics.MeshCollisionAPI.Apply(m.GetPrim()).CreateApproximationAttr('none')
    else:
     if 'normals' in p:m.CreateNormalsAttr(p['normals'].tolist());m.SetNormalsInterpolation('vertex')
     mat=UsdShade.Material.Define(stage,'/Asset/materials/'+safe);s=UsdShade.Shader.Define(stage,str(mat.GetPath())+'/surface');s.CreateIdAttr('UsdPreviewSurface')
     s.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*linear(p['color'])));s.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(p['roughness']);s.CreateInput('metallic',Sdf.ValueTypeNames.Float).Set(p['metallic']);s.CreateInput('opacity',Sdf.ValueTypeNames.Float).Set(p.get('opacity',1));mat.CreateSurfaceOutput().ConnectToSource(s.ConnectableAPI(),'surface');UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(mat)
    stl(folder/(safe+'.stl'),p);record[kind].append({'file':safe+'.stl','color':p['color'],'opacity':p.get('opacity',1),'name':p['name'],'link':p.get('link','')})
  stage.GetRootLayer().Save();(folder/'index.json').write_text(json.dumps(record,separators=(',',':')))

def export_layout(data=None):
 data=data or json.loads((STATE_ROOT/'layout.json').read_text());tf=transforms(data);out=ROOT/'exports'
 utm_kin=json.loads((ROOT/'assets/utm-kinematics.json').read_text())
 utm_meta=json.loads((ROOT/'assets/utm.json').read_text())
 utm_groups={key:{p['name']:p['group'] for p in utm_meta[key]} for key in ('parts','collisions')}
 # Small placement layer references immutable product geometry.
 stage=Usd.Stage.CreateNew(str(out/'workcell.tmp.usda'));UsdGeom.SetStageMetersPerUnit(stage,1);UsdGeom.SetStageUpAxis(stage,'Z');r=UsdGeom.Xform.Define(stage,'/World');stage.SetDefaultPrim(r.GetPrim());r.GetPrim().SetCustomData({'placementCalibrated':False,'hardwareConnected':False,'source':'layout.json','robotPose':'static official home snapshot'})
 urdf=E.Element('robot',name='ax4lab_workcell_snapshot');E.SubElement(urdf,'link',name='world')
 for e in data['entities']:
  name=e['id'];asset=e['asset'];x=UsdGeom.Xform.Define(stage,'/World/'+name);x.GetPrim().GetReferences().AddReference('./assets/'+asset+'/model.usdc');x.AddTransformOp().Set(Gf.Matrix4d(*tf[name].T.ravel().tolist()))
  x.GetPrim().SetCustomData({'source':e['source'],'label':e['label']})
  link=E.SubElement(urdf,'link',name=name);idx=json.loads((out/'assets'/asset/'index.json').read_text())
  for kind,key in [('visual','parts'),('collision','collisions')]:
   for i,p in enumerate(idx[key]):
    dz=bed_offset_m(e) if asset=='printer' and p.get('link')=='bed_z' else 0
    scale=1.0
    if asset=='utm':
     dz,scale=group_z_transform(utm_kin,utm_kin['calibrated_gap_mm'],utm_groups[key][p['name']])
    if dz or scale!=1.0:
     prim=stage.GetPrimAtPath(f'/World/{name}/{key}/{key}_{i:04d}')
     xform=UsdGeom.Xformable(prim)
     if dz:xform.AddTranslateOp().Set(Gf.Vec3d(0,0,dz))
     if scale!=1.0:xform.AddScaleOp().Set(Gf.Vec3f(1,1,scale))
    v=E.SubElement(link,kind,name=p['name']);mesh=E.SubElement(E.SubElement(v,'geometry'),'mesh',filename='assets/'+asset+'/'+p['file'])
    if scale!=1.0:mesh.set('scale',f'1 1 {scale}')
    if dz:E.SubElement(v,'origin',xyz=f'0 0 {dz}',rpy='0 0 0')
    if kind=='visual':
     mat=E.SubElement(v,'material',name=asset+p['file']);E.SubElement(mat,'color',rgba=' '.join(map(str,[int(p['color'][i:i+2],16)/255 for i in (1,3,5)]+[p['opacity']])))
  from scipy.spatial.transform import Rotation
  j=E.SubElement(urdf,'joint',name=name+'_mount',type='fixed');E.SubElement(j,'parent',link='world');E.SubElement(j,'child',link=name);E.SubElement(j,'origin',xyz=' '.join(map(str,tf[name][:3,3])),rpy=' '.join(map(str,Rotation.from_matrix(tf[name][:3,:3]).as_euler('xyz'))))
 stage.GetRootLayer().Save();os.replace(out/'workcell.tmp.usda',out/'workcell.usda');stage=None
 E.indent(urdf);tmp=out/'workcell_snapshot.urdf.tmp';tmp.write_bytes(E.tostring(urdf,encoding='utf-8',xml_declaration=True));os.replace(tmp,out/'workcell_snapshot.urdf')
 from moveit_export import export_moveit
 export_moveit(data)
 (out/'layout.json').write_text(json.dumps(data,ensure_ascii=False,indent=2));return {'usd':'exports/workcell.usda','urdf':'exports/workcell.urdf'}
if __name__=='__main__':
 if '--assets' in sys.argv:prepare_assets()
 print(json.dumps(export_layout()))
