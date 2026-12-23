"""Table-supported object registration. Pure numerical code, no hardware control."""
import math
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial import cKDTree

def local_points(points,q):
 c,s=np.cos(q[2]),np.sin(q[2]);return (points-[q[0],q[1],0])@np.array([[c,-s,0],[s,c,0],[0,0,1]])

def register_planar(observed,reference,normals,seed,max_translation=.12,max_yaw_deg=25,landmark=None,heading=None,fixed_yaw=None):
 points=np.asarray(observed,float);ref=np.asarray(reference,float);normals=np.asarray(normals,float);initial=np.asarray(seed,float)
 if points.ndim!=2 or points.shape[1:]!=(3,) or len(points)<100 or ref.shape!=normals.shape or len(ref)<100 or not np.isfinite(points).all() or not np.isfinite(ref).all():raise ValueError('Insufficient or invalid surface points')
 tree=cKDTree(ref);q=initial.copy();bounds=(initial-[max_translation,max_translation,math.radians(max_yaw_deg)],initial+[max_translation,max_translation,math.radians(max_yaw_deg)]);converged=False
 if fixed_yaw is not None:q[2]=float(fixed_yaw)
 for iteration in range(70):
  local=local_points(points,q);distance,ids=tree.query(local);keep=distance<.04
  if keep.sum()<100:raise ValueError('Too few surface correspondences')
  p=points[keep];target=ref[ids[keep]];n=normals[ids[keep]]
  weight=len(p)*2
  def residual(a):
   values=np.sum((local_points(p,a)-target)*n,axis=1)
   if heading is not None and fixed_yaw is None:
    angle=math.atan2(math.sin(a[2]-heading),math.cos(a[2]-heading))
    # A measured long face supplies heading even if a corner is missing.
    # Keep its weight proportional to surface samples, not their square.
    values=np.r_[values,np.full(max(1,len(p)//4),angle*.10)]
   if landmark is not None:
    c,s=np.cos(a[2]),np.sin(a[2]);v=np.asarray(landmark['local_xy']);pred=np.array([c*v[0]-s*v[1],s*v[0]+c*v[1]])+a[:2]
    values=np.r_[values,(pred-landmark['world_xy'])*weight]
    if 'yaw_rad' in landmark:values=np.r_[values,math.atan2(math.sin(a[2]-landmark['yaw_rad']),math.cos(a[2]-landmark['yaw_rad']))*.1*weight]
   return values
  def jac(a):
   v=local_points(p,a);c,s=np.cos(a[2]),np.sin(a[2]);j=np.c_[-c*n[:,0]+s*n[:,1],-s*n[:,0]-c*n[:,1],v[:,1]*n[:,0]-v[:,0]*n[:,1]]
   if heading is not None and fixed_yaw is None:j=np.vstack([j,np.tile([0.,0.,.10],(max(1,len(p)//4),1))])
   if landmark is not None:
    x,y=landmark['local_xy'];j=np.vstack([j,np.array([[1,0,-s*x-c*y],[0,1,c*x-s*y]])*weight])
    if 'yaw_rad' in landmark:j=np.vstack([j,[0,0,.1*weight]])
   return j
  if fixed_yaw is None:
   fit=least_squares(residual,q,jac=jac,bounds=bounds,loss='soft_l1',f_scale=.003,x_scale=[.1,.1,1],max_nfev=25,ftol=1e-9,xtol=1e-9,gtol=1e-9);next_q=fit.x
  else:
   # A measured front-plane normal already supplies yaw. Partial/internal CAD
   # correspondences may refine XY, but must not override that observation.
   lift=lambda xy:np.r_[xy,float(fixed_yaw)]
   fit=least_squares(lambda xy:residual(lift(xy)),q[:2],jac=lambda xy:jac(lift(xy))[:,:2],bounds=(bounds[0][:2],bounds[1][:2]),loss='soft_l1',f_scale=.003,x_scale=[.1,.1],max_nfev=25,ftol=1e-9,xtol=1e-9,gtol=1e-9);next_q=lift(fit.x)
  delta=next_q-q;q=next_q
  if np.linalg.norm(delta[:2])<.0001 and abs(delta[2])<.001:converged=True;break
 local=local_points(points,q);distance,ids=tree.query(local);keep=distance<.012
 n=normals[ids[keep]];v=local[keep];c,s=np.cos(q[2]),np.sin(q[2]);j=np.c_[-c*n[:,0]+s*n[:,1],-s*n[:,0]-c*n[:,1],(v[:,1]*n[:,0]-v[:,0]*n[:,1])/.15]
 eigen=np.linalg.eigvalsh(j.T@j/max(len(j),1));ratio=float(max(0,eigen[0])/max(eigen[-1],1e-12));fitness=float(keep.mean());rmse=float(np.sqrt(np.mean(distance[keep]**2))) if keep.any() else 1
 issues=[]
 if not converged:issues.append('정합이 수렴하지 않았습니다')
 if keep.sum()<150 or fitness<.55 or rmse>.008:issues.append('관측 표면과 모델의 일치도가 낮습니다')
 if ratio<.003:issues.append('위치·회전을 결정할 면이 충분히 보이지 않습니다')
 if np.any(abs(q[:2]-initial[:2])>max_translation*.98) or abs(q[2]-initial[2])>math.radians(max_yaw_deg)*.98:issues.append('현재 배치의 탐색 범위를 벗어났습니다')
 return {'accepted':not issues,'xy_yaw':q.tolist(),'fitness':fitness,'rmse_mm':rmse*1000,'observability':ratio,'inlier_points':int(keep.sum()),'points':len(points),'iterations':iteration+1,'last_step_mm':float(np.linalg.norm(delta[:2])*1000),'last_step_yaw_deg':float(abs(math.degrees(delta[2]))),'issues':issues}


def fascia_direction(pan,components):
 """Identify both sides of the LCD, not the largest (also blue) rear logo.

 The MW-II pan is offset toward the rear. Its display strip is 95--140 mm
 from the pan axis; the rear logo is closer. The LCD interrupts the front
 strip, so separate blue patches must bracket the pan's tangential center.
 These tests use object-relative geometry and allow the scale to rotate.
 """
 pan=np.asarray(pan,float)
 panels=[]
 for points in components:
  delta=np.asarray(pan)-np.mean(points,axis=0);distance=np.linalg.norm(delta)
  if .075<distance<.14:panels.append((math.atan2(delta[1],delta[0]),points))
 if not panels:raise ValueError('저울 표시부 방향을 확인하지 못했습니다')
 candidates=[];seen=set()
 for heading,_ in panels:
  ids=tuple(i for i,(angle,_) in enumerate(panels) if abs(math.atan2(math.sin(angle-heading),math.cos(angle-heading)))<math.radians(65))
  if ids in seen or len(ids)<2:continue
  seen.add(ids);patches=[panels[i][1] for i in ids];panel=np.vstack(patches)
  values,vectors=np.linalg.eigh(np.cov(panel.T))
  if values[1]<values[0]*5 or np.sqrt(values[1])<.025:continue
  axis=vectors[:,-1];direction=np.array([axis[1],-axis[0]])
  if direction@(pan-np.mean(panel,axis=0))<0:direction=-direction
  normal_distance=direction@(pan-np.mean(panel,axis=0))
  centers=np.array([np.mean(p,axis=0) for p in patches]);along=(centers-pan)@axis
  if not .095<normal_distance<.14 or not (along.min()<-.015 and along.max()>.015):continue
  candidates.append((direction,float(values[1]/max(values[0],1e-12))))
 if len(candidates)!=1:raise ValueError('저울 표시부의 LCD 양옆을 구분하지 못했습니다')
 return candidates[0]
