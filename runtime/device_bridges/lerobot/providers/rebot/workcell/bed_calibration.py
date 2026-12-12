"""RGB-D plane measurement in camera coordinates; never controls printer axes."""
import math
import numpy as np

def fit_plane(points,threshold_m=.003):
 p=np.asarray(points,float);p=p[np.isfinite(p).all(1)]
 if len(p)<80:raise ValueError('Insufficient depth points')
 # Fixed seed makes replay of the recorded capture reproducible.
 rng=np.random.default_rng(42);best=np.zeros(len(p),bool)
 sample=p if len(p)<=3000 else p[rng.choice(len(p),3000,replace=False)]
 for _ in range(160):
  a,b,c=sample[rng.choice(len(sample),3,replace=False)]
  n=np.cross(b-a,c-a);length=np.linalg.norm(n)
  if length<1e-9:continue
  n/=length;mask=np.abs((p-a)@n)<threshold_m
  if mask.sum()>best.sum():best=mask
 if best.sum()<80 or best.mean()<.65:raise ValueError('No dominant plane')
 for _ in range(3):
  center=p[best].mean(0);_,s,v=np.linalg.svd(p[best]-center,full_matrices=False);normal=v[-1]
  if normal[2]>0:normal=-normal
  best=np.abs((p-center)@normal)<threshold_m
 spans=np.ptp((p[best]-center)@v[:2].T,axis=0)
 if min(spans)<.025:raise ValueError('Plane patch too narrow')
 return {'normal':normal.tolist(),'center':center.tolist(),'d':float(-normal@center),'rms_mm':float(np.sqrt(np.mean(((p[best]-center)@normal)**2))*1000),'inlier_fraction':float(best.mean()),'points':int(best.sum()),'span_mm':(spans*1000).tolist()}

def relative_height_mm(support,bed):
 n=np.array(support['normal']);b=np.array(bed['normal'])
 angle=math.degrees(math.acos(float(np.clip(n@b,-1,1))))
 if angle>5:raise ValueError(f'Bed/support normals disagree: {angle:.2f} deg')
 return float((np.array(bed['center'])@n+support['d'])*1000)

def bed_down_from_height(height_mm,zero_surface_height_mm):
 q=float(zero_surface_height_mm)-float(height_mm)
 if not math.isfinite(q) or not 0<=q<=260:raise ValueError(f'Measured bed outside model travel: {q:.3f} mm')
 return q

def bed_offset_m(entity):
 # Packed asset was baked at bed_down=260 mm. Upward shift for smaller q.
 return (260-float(entity.get('state',{}).get('bed_down_mm',260)))/1000
