#!/usr/bin/env python3
"""Replay verification: rotate paired RGB-D camera axes, then recover the same table frame.
This is a synthetic optical roll, not evidence of a physical camera relocation.
"""
import numpy as np,json,sys,cv2
from pathlib import Path
from table_alignment import align_table,camera_cloud
import argparse
parser=argparse.ArgumentParser();parser.add_argument('--capture',type=Path,required=True);args=parser.parse_args();r=args.capture;d=dict(np.load(r/'frame-000.npz'));m=json.loads((r/'metadata.json').read_text());original=align_table(d,m);p,uv,valid=camera_cloud(d,m);rot=np.array([[0,1,0],[-1,0,0],[0,0,1]])
height,width=d['rgb'].shape[:2];new={'rgb':np.rot90(d['rgb']),'xyz_m':p@rot.T,'uv':np.c_[d['uv'][:,1],1-1/width-d['uv'][:,0]]};new['xyz_m'][~valid]=0
intr=m['intrinsics'];meta=json.loads(json.dumps(m));meta['depth_to_color']={'rotation':np.eye(3).ravel().tolist(),'translation':[0,0,0]};coef=intr['coeffs'];meta['intrinsics']={'width':height,'height':width,'fx':intr['fy'],'fy':intr['fx'],'ppx':intr['ppy'],'ppy':width-1-intr['ppx'],'coeffs':[coef[0],coef[1],-coef[3],coef[2],coef[4]]}
result=align_table(new,meta);transform=np.eye(4);transform[:3,:3]=rot;expected=np.array(original['world_from_color'])@np.linalg.inv(transform);actual=np.array(result['world_from_color']);error=np.linalg.norm(actual[:3,3]-expected[:3,3])*1000;angle=np.degrees(np.arccos(np.clip((np.trace(actual[:3,:3]@expected[:3,:3].T)-1)/2,-1,1)));print('camera roll90: position error mm',error,'angle error deg',angle,'width',result['width_mm']);assert error<8 and angle<1
(Path(__file__).resolve().parent/'evidence/camera-roll-verification.json').write_text(json.dumps({'passed':True,'synthetic_camera_roll_deg':90,'frame_translation_difference_mm':error,'frame_rotation_difference_deg':angle,'detected_table_width_mm':result['width_mm'],'physical_camera_moved':False},indent=2))
