"""Offline official-model Placo comparison: folded home and Seeed demo, 6 axes."""
import json,time
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation as R
from rebot_vr_mock.model import build_model,demo_positions
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.placo_ik import PlacoIK
root=Path(__file__).resolve().parents[1];share=root/'src/rebot_vr_mock'
u,_=build_model(share/'vendor')
vel={n:c['max_velocity'] for n,c in load_moveit_config(share/'config/seeed')['robot_description_planning']['joint_limits'].items()}
rows=[]
for side in ('left','right'):
 ik=PlacoIK(u,side,vel,.02)
 for stage,start_q in [('home',[0.]*6),('seeed_demo',demo_positions(share/'vendor'))]:
  for kind in ('X','Y','Z','Rx','Ry','Rz'):
   for sign in (-1,1):
    q={n:0. for n in ik.joint_names}
    for s in ('left','right'):
     for i,v in enumerate(start_q,1):q[f'{s}_joint{i}']=v
    start=ik.forward(q);goal=start.copy();axis='xyz'.index(kind[-1].lower())
    if len(kind)==1:goal[axis,3]+=sign*.02
    else:goal[:3,:3]=R.from_rotvec(np.eye(3)[axis]*sign*np.radians(5)).as_matrix()@goal[:3,:3]
    durations=[];maxstep=0
    for step in range(200):
     begin=time.perf_counter();result=ik.step(q,goal);durations.append(time.perf_counter()-begin)
     maxstep=max(maxstep,max(abs(result[n]-q[n]) for n in result));q.update(result)
    actual=ik.forward(q)
    rows.append(dict(side=side,stage=stage,axis=kind,sign=sign,
     translation_mm=((actual[:3,3]-start[:3,3])*1000).tolist(),
     rotation_world_deg=np.degrees(R.from_matrix(actual[:3,:3]@start[:3,:3].T).as_rotvec()).tolist(),
     position_error_mm=float(np.linalg.norm(actual[:3,3]-goal[:3,3])*1000),
     rotation_error_deg=float(np.degrees(R.from_matrix(actual[:3,:3]@goal[:3,:3].T).magnitude())),
     mean_solve_ms=float(np.mean(durations)*1000),max_step_rad=maxstep))
(root/'evidence/placo-offline-axes.json').write_text(json.dumps(rows,indent=2)+'\n')
for stage in ('home','seeed_demo'):
 r=[x for x in rows if x['stage']==stage]
 print(stage,'position max mm',max(x['position_error_mm'] for x in r),'rotation max deg',max(x['rotation_error_deg'] for x in r),'mean solve ms',np.mean([x['mean_solve_ms'] for x in r]))
 print('limited',[(x['side'],x['axis'],x['sign'],round(x['position_error_mm'],2),round(x['rotation_error_deg'],2)) for x in r if x['position_error_mm']>1 or x['rotation_error_deg']>.5])
