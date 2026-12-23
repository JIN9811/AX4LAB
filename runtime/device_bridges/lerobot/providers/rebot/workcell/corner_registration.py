"""Recover a known rectangular base from only its visible front/side corner."""
import math
import numpy as np

def connected_line(mask,along):
 """Count the observed continuous span, not gaps between separate objects."""
 ids=np.flatnonzero(mask)
 if not len(ids):return mask
 order=ids[np.argsort(along[ids])];groups=np.split(order,np.flatnonzero(np.diff(along[order])>.012)+1)
 group=max(groups,key=lambda g:np.ptp(along[g]));result=np.zeros_like(mask)
 if np.ptp(along[group])>=.065:result[group]=True
 return result

def register_box_corner(points,seed,sign,width=.392,depth=.406,end_sign=-1):
 p=np.asarray(points)[:,:2];seed=np.asarray(seed);nominal=np.array([sign*width/2,end_sign*depth/2]);best=None
 if len(p)<160:raise ValueError('프린터 하단 모서리의 깊이점이 부족합니다')
 for yaw in np.linspace(seed[2]-.30,seed[2]+.30,121):
  c,s=np.cos(yaw),np.sin(yaw);rot=np.array([[c,-s],[s,c]]);uv=p@rot;prior=seed[:2]@rot+nominal
  # Independent line offsets, bounded near the selected known corner.
  choices=[]
  for dim in [0,1]:
   values=uv[:,dim];bins=prior[dim]+np.arange(-.085,.086,.002);hist,edges=np.histogram(values,bins);choices.append([(edges[i]+edges[i+1])/2 for i in np.argsort(hist)[-4:]])
  for cx in choices[0]:
   for cy in choices[1]:
    dx=sign*(uv[:,0]-cx);dy=-end_sign*(uv[:,1]-cy)
    side=connected_line((abs(dx)<.003)&(dy>.012)&(dy<.25),uv[:,1]);front=connected_line((abs(dy)<.003)&(dx<-.012)&(dx>-.25),uv[:,0]);counts=[int(side.sum()),int(front.sum())]
    if min(counts)<50:continue
    if np.ptp(uv[side,1])<.065 or np.ptp(uv[front,0])<.065:continue
    # A dense internal trim line is not an outside edge. Penalize a candidate
    # that places observed base points beyond either visible body boundary.
    # Keep a noise margin and a soft score: nearby equipment is also in the ROI.
    outside=(dx>.010)|(dy<-.010)
    score=min(counts)*2+sum(counts)-2*int(outside.sum())
    if best is None or score>best[0]:best=(score,yaw,np.array([cx,cy]),side,front)
 if best is None:raise ValueError('보이는 코너에 연결된 직각 두 변을 확인하지 못했습니다')
 _,yaw,corner,side,front=best
 from scipy.optimize import least_squares
 q=np.r_[corner@np.array([[np.cos(yaw),np.sin(yaw)],[-np.sin(yaw),np.cos(yaw)]]),yaw]
 for _ in range(4):
  def residual(q):
   c,s=np.cos(q[2]),np.sin(q[2]);u=(p-q[:2])@np.array([[c,-s],[s,c]]);return np.r_[u[side,0],u[front,1]]
  fit=least_squares(residual,q,loss='soft_l1',f_scale=.002,x_scale=[.1,.1,1]);q=fit.x
  c,s=np.cos(q[2]),np.sin(q[2]);u=(p-q[:2])@np.array([[c,-s],[s,c]]);dx=sign*u[:,0];dy=-end_sign*u[:,1];side=connected_line((abs(dx)<.004)&(dy>.012)&(dy<.25),u[:,1]);front=connected_line((abs(dy)<.004)&(dx<-.012)&(dx>-.25),u[:,0])
  if min(side.sum(),front.sum())<50:raise ValueError('프린터 모서리의 연속 관측이 부족합니다 (분리된 잡음점 제외)')
 if min(side.sum(),front.sum())<50 or abs(math.atan2(math.sin(q[2]-seed[2]),math.cos(q[2]-seed[2])))>.30:raise ValueError('코너의 방향/깊이 정합이 불안정합니다')
 rms=float(np.sqrt(np.mean(residual(q)**2))*1000);rotation=np.array([[c,-s],[s,c]]);root=q[:2]-rotation@nominal
 return {'initial':np.r_[root,q[2]].tolist(),'landmark':{'local_xy':nominal.tolist(),'world_xy':q[:2].tolist(),'yaw_rad':float(q[2])},'corner_rms_mm':rms,'line_points':[int(side.sum()),int(front.sum())],'line_spans_mm':[float(np.ptp(u[side,1])*1000),float(np.ptp(u[front,0])*1000)]}
