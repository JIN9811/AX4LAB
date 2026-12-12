"""Re-estimate camera pose from the wood tabletop plane, two side lines and end line."""
import math
import cv2
import numpy as np
from bed_calibration import fit_plane

def camera_cloud(data,metadata):
 xyz=data['xyz_m'];ex=metadata['depth_to_color'];p=xyz@np.asarray(ex['rotation']).reshape(3,3)+ex['translation'];h,w=data['rgb'].shape[:2];uv=data['uv']*[w,h]
 valid=np.isfinite(p).all(1)&np.isfinite(uv).all(1)&(xyz[:,2]>.1)&(xyz[:,2]<3)&(uv[:,0]>=0)&(uv[:,0]<w)&(uv[:,1]>=0)&(uv[:,1]<h)
 return p,uv,valid

def pixels_on_plane(pixels,intr,plane):
 k=np.array([[intr['fx'],0,intr['ppx']],[0,intr['fy'],intr['ppy']],[0,0,1]])
 xy=cv2.undistortPoints(np.asarray(pixels,float).reshape(-1,1,2),k,np.asarray(intr['coeffs'])).reshape(-1,2);rays=np.c_[xy,np.ones(len(xy))];den=rays@np.asarray(plane['normal'])
 if np.any(abs(den)<.1):raise ValueError('상판을 보는 각도가 너무 낮습니다')
 return rays*(-plane['d']/den)[:,None]

def table_center_depth(data,meta,transform,center_world=(.45,0.,0.)):
 """Native depth near the known 900 mm table center, with plane fallback if occluded."""
 tf=np.asarray(transform);center_world=np.asarray(center_world,float)
 expected=tf[:3,:3].T@(center_world-tf[:3,3]);n=tf[2,:3]
 p,uv,valid=camera_cloud(data,meta);h,w=data['rgb'].shape[:2]
 pix=np.clip(np.nan_to_num(uv).astype(int),[0,0],[w-1,h-1]);hsv=cv2.cvtColor(data['rgb'],cv2.COLOR_RGB2HSV)[pix[:,1],pix[:,0]]
 intr=meta['intrinsics'];k=np.array([[intr['fx'],0,intr['ppx']],[0,intr['fy'],intr['ppy']],[0,0,1]],float)
 center_uv,_=cv2.projectPoints(expected.reshape(1,3),np.zeros(3),np.zeros(3),k,np.asarray(intr['coeffs'],float))
 keep=valid&(np.linalg.norm(uv-center_uv.reshape(2),axis=1)<8)&(abs((p-expected)@n)<.015)&(hsv[:,0]>8)&(hsv[:,0]<30)&(hsv[:,1]>65)&(hsv[:,1]<220)&(hsv[:,2]>80)
 if keep.sum()<20:return expected,{'source':'observed_table_plane','points':int(keep.sum())}
 # Sample a patch rather than one noisy pixel, but intersect the center ray:
 # the centroid of the visible patch need not be the geometric table center.
 offset=float(np.median(p[keep]@n));center=expected*(offset/float(expected@n))
 return center,{'source':'table_center_native_depth','points':int(keep.sum()),'pixel':center_uv.reshape(2).tolist()}

def align_table(data,meta,width_m=.9):
 p,uv,valid=camera_cloud(data,meta);rgb=data['rgb'];h,w=rgb.shape[:2];pix=np.clip(np.nan_to_num(uv).astype(int),[0,0],[w-1,h-1]);hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV);color=hsv[pix[:,1],pix[:,0]]
 wood=valid&(color[:,0]>8)&(color[:,0]<30)&(color[:,1]>65)&(color[:,1]<220)&(color[:,2]>80)
 def component(keep):
  mask=np.zeros((h,w),np.uint8);mask[pix[keep,1],pix[keep,0]]=255;mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8));count,labels,stats,_=cv2.connectedComponentsWithStats(mask)
  if count<2:raise ValueError('목재 상판이 보이지 않습니다')
  return labels[pix[:,1],pix[:,0]]==1+np.argmax(stats[1:,4])
 wood&=component(wood);a=p[wood]
 if len(a)<2000:raise ValueError('상판 관측 면적이 부족합니다')
 a=a[np.random.default_rng(5).choice(len(a),min(len(a),10000),False)];plane=fit_plane(a,threshold_m=.006);n=np.asarray(plane['normal']);dist=p@n+plane['d'];wood&=abs(dist)<.004;wood&=component(wood)
 # The white desk identifies which direction is away from the UTM.
 white=valid&(color[:,1]<60)&(color[:,2]>150)&(dist>.15)&(dist<.23)
 if white.sum()<1000:raise ValueError('작업대 방향을 구분할 높은 흰색 책상이 보이지 않습니다')
 desk_center=np.median(p[white],axis=0);u=np.array([1.,0,0]);u-=n*(u@n);u/=np.linalg.norm(u);v=np.cross(n,u);basis=np.array([u,v]);center=-plane['d']*n
 xy=(p[wood]-center)@basis.T;rect=cv2.minAreaRect(xy.astype('f4'));box=cv2.boxPoints(rect);sizes=np.asarray(rect[1]);
 if not .85<max(sizes)<1.0 or not .35<min(sizes)<.70:raise ValueError('알려진 작업대 외곽(폭900mm)과 관측 형상이 다릅니다')
 lengths=np.linalg.norm(np.roll(box,-1,axis=0)-box,axis=1);i=np.argmax(lengths);y=box[(i+1)%4]-box[i];y/=np.linalg.norm(y);x=np.array([y[1],-y[0]])
 if (((desk_center-center)@basis.T)-np.asarray(rect[0]))@x<0:x=-x
 wx=x@basis;wy=np.cross(n,wx);bounds_y=np.percentile(p[wood]@wy,[.2,99.8]);x0=np.percentile(p[wood]@wx,.2);y0=bounds_y.mean()
 edges=cv2.Canny(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),40,100);iy,ix=np.nonzero(edges);ep=pixels_on_plane(np.c_[ix,iy],meta['intrinsics'],plane)
 ex=ep@wx-x0;ey=ep@wy-y0;length=float(min(sizes))
 def line_fit(a,b):
  if len(a)<25:raise ValueError('상판 모서리 픽셀이 부족합니다')
  # The end rail has two parallel contrasts. Pick its outer boundary consistently,
  # not whichever edge happens to receive one more Canny pixel after camera rotation.
  order=np.lexsort((b,a));a,b=a[order],b[order];rng=np.random.default_rng(81);candidates=[]
  for _ in range(400):
   i,j=rng.choice(len(a),2,False)
   if abs(a[i]-a[j])<.06:continue
   slope=(b[i]-b[j])/(a[i]-a[j])
   if abs(slope)>.12:continue
   intercept=b[i]-slope*a[i];mask=abs(b-(slope*a+intercept))<.0025
   if mask.sum()<25 or np.ptp(a[mask])<.25:continue
   slope,intercept=np.polyfit(a[mask],b[mask],1)
   candidates.append((int(mask.sum()),float(intercept),float(slope)))
  if not candidates:raise ValueError('직선 모서리를 확인하지 못했습니다')
  strongest=max(c[0] for c in candidates)
  count,intercept,slope=min((c for c in candidates if c[0]>=strongest*.75),key=lambda c:c[1])
  for _ in range(3):
   mask=abs(b-(slope*a+intercept))<.0025;slope,intercept=np.polyfit(a[mask],b[mask],1)
  return float(slope),float(intercept),int(mask.sum())
 # The long, observed UTM-side end edge supplies heading. Find the two
 # parallel side offsets independently: forcing the nominal 900 mm spacing
 # during line selection produced spurious +/-4 degree heading modes.
 keep=(abs(ey)<.24)&(ex>-.05)&(ex<.025);end_slope,end_intercept,end_count=line_fit(ey[keep],ex[keep])
 slope=-end_slope
 offsets=[];diagnostic=[]
 for sign in [-1,1]:
  keep=(ex>length*.15)&(ex<length*.95)&(abs(ey-sign*width_m/2)<.045)
  intercepts=ey[keep]-slope*ex[keep]
  hist,bins=np.histogram(intercepts,bins=np.arange(sign*width_m/2-.05,sign*width_m/2+.051,.001))
  smooth=np.convolve(hist,np.ones(5),mode='same');idx=int(np.argmax(smooth));mid=(bins[idx]+bins[idx+1])/2
  close=abs(intercepts-mid)<.003
  if close.sum()<25:raise ValueError('Insufficient table side edge support')
  offsets.append(float(np.median(intercepts[close])));diagnostic.append(int(close.sum()))
 mid=float(np.mean(offsets));width=abs(offsets[1]-offsets[0])/np.sqrt(1+slope*slope)
 if abs(width-width_m)>.02:raise ValueError(f'Table width {width}')
 axis=wx+wy*slope;axis/=np.linalg.norm(axis);side=np.cross(n,axis)
 # Intersection of the end line and the midline between the two side edges.
 ox=(end_intercept+end_slope*mid)/(1-end_slope*slope);oy=slope*ox+mid
 old_origin=wx*x0+wy*y0-n*plane['d'];origin=old_origin+wx*ox+wy*oy;wx,wy=axis,side;x0=origin@wx;y0=origin@wy
 def project(points):
  intr=meta['intrinsics'];k=np.array([[intr['fx'],0,intr['ppx']],[0,intr['fy'],intr['ppy']],[0,0,1]])
  uv,_=cv2.projectPoints(np.asarray(points),np.zeros(3),np.zeros(3),k,np.asarray(intr['coeffs']));return np.rint(uv.reshape(-1,2)).astype(int).ravel().tolist()
 edge_pixels=[project([origin+wx*.05+wy*z,origin+wx*length+wy*z]) for z in [-width/2,width/2]]+[project([origin-wy*width/2,origin+wy*width/2])]
 origin=wx*x0+wy*y0-n*plane['d'];rotation=np.array([wx,wy,n]);tf=np.eye(4);tf[:3,:3]=rotation;tf[:3,3]=-rotation@origin
 return {'world_from_color':tf.tolist(),'width_mm':width*1000,'plane_rms_mm':plane['rms_mm'],'wood_plane':plane,'edge_pixels':edge_pixels,'edge_support_pixels':diagnostic+[end_count],'method':'table_plane_two_sides_and_end','absolute_accuracy_verified':False}
