"""Preserve the original arm URDF joints while adding independently placed assets."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json,sys,os,shutil,filecmp
from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np
from scipy.spatial.transform import Rotation
from layout import ROOT,transforms
VR=RUNTIME_ROOT;PKG=VR/'src/rebot_vr_mock';sys.path.insert(0,str(PKG))
try:
 from rebot_vr_mock.model import build_model
except ModuleNotFoundError:
 build_model=None

def set_origin(j,t):
 o=j.find('origin')
 if o is None:o=E.SubElement(j,'origin')
 o.set('xyz',' '.join(map(str,t[:3,3])));o.set('rpy',' '.join(map(str,Rotation.from_matrix(t[:3,:3]).as_euler('xyz'))))

def export_moveit(layout):
 out=ROOT/'exports';tf=transforms(layout);cache=out/'assets/robot_description'
 if (cache/'source.urdf').exists():
  xml=(cache/'source.urdf').read_text();semantic=(cache/'source.srdf').read_text()
 else:
  if build_model is None:raise RuntimeError('Robot description cache is missing; rebuild with the original workspace.')
  xml,semantic=build_model(PKG/'vendor',managed_grippers=True);cache.mkdir(parents=True,exist_ok=True)
  (cache/'source.urdf').write_text(xml);(cache/'source.srdf').write_text(semantic)
 root=E.fromstring(xml)
 from gripper_export import complete_description
 complete_description(root)
 # Preserve official articulation, joint limits, gripper calibration and SRDF.
 for id,jname in [('bench','table_mount'),('left_arm','left_mount'),('right_arm','right_mount')]:set_origin(root.find(f"joint[@name='{jname}']"),tf[id])
 for m in root.findall('.//mesh'):
  path=m.get('filename')
  if path.startswith('package://rebot_vr_mock/'):
   rel=path.removeprefix('package://rebot_vr_mock/');dst=out/'assets/robot_description'/rel
   if (PKG/rel).exists() and (not dst.exists() or not filecmp.cmp(PKG/rel,dst,shallow=False)):
    dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(PKG/rel,dst)
   m.set('filename','assets/robot_description/'+rel)
 # Collision objects here are fixed equipment, not extra controllable motors.
 snap=E.parse(out/'workcell_snapshot.urdf').getroot()
 for e in layout['entities']:
  if e['id'] in ['bench','left_arm','right_arm']:continue
  root.append(snap.find(f"link[@name='{e['id']}']"));root.append(snap.find(f"joint[@name='{e['id']}_mount']"))
 # Scene URDF cannot start a controller; ROS2 control stays in the runtime's original description.
 for c in root.findall('ros2_control'):root.remove(c)
 E.indent(root);p=out/'workcell.urdf.tmp';p.write_bytes(E.tostring(root,encoding='utf-8',xml_declaration=True));os.replace(p,out/'workcell.urdf')
 (out/'workcell.srdf').write_text(semantic)
 return len(root.findall('joint'))
