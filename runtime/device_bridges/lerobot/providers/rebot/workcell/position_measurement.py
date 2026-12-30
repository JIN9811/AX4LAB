"""D555 capture -> tabletop poses for the selected existing scene objects."""
import json,math
from pathlib import Path
import cv2
import numpy as np
from scipy.spatial.transform import Rotation
from scipy.optimize import least_squares
from layout import ROOT,transforms
from table_alignment import align_table,camera_cloud,pixels_on_plane,table_center_depth
from camera_consensus import camera_consensus,StationaryView
from camera_imu import refine_table_pose
from bed_calibration import fit_plane
from corner_registration import register_box_corner
from position_registration import local_points,register_planar,fascia_direction
from height_measurement import support_update,bed_surface,summarize_bed,camera_plane_above_support
from scale_mask import segment_body
from scale_heading import estimate_heading
from printer_mask import scale_exclusion,connected_body
from printer_registration import register_printer

def voxel(points,size=.003):
 return points[np.unique(np.round(points/size).astype(int),axis=0,return_index=True)[1]]

def scale_heading_or_retained(rgb,intr,camera,pan,coarse_direction,seed,mask):
 # Color patches locate the front; only physical straight edges set its angle.
 # Missing edges must retain the saved angle, never restore the biased PCA yaw.
 try:
  direction,details=estimate_heading(rgb,intr,camera,pan,coarse_direction,body_mask=mask)
  return direction,{**details,'observed':True}
 except ValueError as err:
  return np.array([np.cos(seed[2]),np.sin(seed[2])]),{'method':'retained_saved_heading','observed':False,'issue':str(err)}

def refine_pan_center(rgb,center,radius,plane,intr):
 # Hough centers jump by whole pixels on the reflective rim. Refine its known
 # 65 mm radius using the RGB edge samples projected onto the observed pan plane.
 edge=cv2.Canny(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),40,100);ys,xs=np.nonzero(edge);pixels=np.c_[xs,ys];rad=np.linalg.norm(pixels-center,axis=1);pixels=pixels[(rad>radius*.75)&(rad<radius*1.25)]
 cp=pixels_on_plane([center],intr,plane)[0];n=np.asarray(plane['normal']);u=np.array([1.,0,0]);u-=n*(u@n);u/=np.linalg.norm(u);basis=np.array([u,np.cross(n,u)]);ep=(pixels_on_plane(pixels,intr,plane)-cp)@basis.T;q=np.zeros(2)
 if len(ep)<60:raise ValueError('짐판 테두리 관측이 부족합니다')
 for _ in range(4):
  delta=ep-q;distance=np.linalg.norm(delta,axis=1);angle=np.arctan2(delta[:,1],delta[:,0]);bins=np.floor((angle+np.pi)/(2*np.pi)*48).astype(int);ids=[]
  for b in range(48):
   candidates=np.flatnonzero((bins==b)&(abs(distance-.065)<.008))
   if len(candidates):ids.append(candidates[np.argmin(abs(distance[candidates]-.065))])
  if len(ids)<34:raise ValueError('짐판 테두리의 원형 방향 정보가 부족합니다')
  chosen=ep[ids];fit=least_squares(lambda x:np.linalg.norm(chosen-x,axis=1)-.065,q,bounds=(-.012,.012),loss='soft_l1',f_scale=.0015);q=fit.x
 cp=cp+q@basis;k=np.array([[intr['fx'],0,intr['ppx']],[0,intr['fy'],intr['ppy']],[0,0,1]]);pixel,_=cv2.projectPoints(cp[None],np.zeros(3),np.zeros(3),k,np.asarray(intr['coeffs']))
 return cp,pixel.ravel()

def scale_observation(data,meta,camera,world,uv,valid,seed,reference=None):
 rgb=data['rgb'];h,w=rgb.shape[:2];intr=meta['intrinsics'];tf=np.asarray(camera['world_from_color']);p,_,_=camera_cloud(data,meta);pix=np.clip(uv.astype(int),[0,0],[w-1,h-1]);hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
 near=valid&(np.linalg.norm(world[:,:2]-seed[:2],axis=1)<.25)&(world[:,2]>.02)&(world[:,2]<.125)
 if near.sum()<300:raise ValueError('저울의 깊이값이 부족합니다')
 lo=np.maximum(pix[near].min(0)-5,0);hi=np.minimum(pix[near].max(0)+5,[w-1,h-1]);x0,y0=lo;x1,y1=hi
 gray=cv2.cvtColor(rgb[y0:y1+1,x0:x1+1],cv2.COLOR_RGB2GRAY);z=float(np.median(p[near,2]));radius=(intr['fx']+intr['fy'])/2*.065/z
 circles=cv2.HoughCircles(cv2.GaussianBlur(gray,(5,5),1),cv2.HOUGH_GRADIENT,1,max(12,radius),param1=80,param2=22,minRadius=max(6,int(radius*.75)),maxRadius=int(radius*1.25))
 if circles is None:raise ValueError('저울 원형 짐판을 찾지 못했습니다')
 matches=[];pan_rejections=[]
 for cx,cy,r in circles[0]:
  center=np.array([cx+x0,cy+y0]);inside=valid&(np.linalg.norm(uv-center,axis=1)<r*.65)
  plane_source='observed_pan_depth';depth_issue=None
  try:plane=fit_plane(p[inside])
  except ValueError as err:
   depth_issue=f'짐판 깊이 평면 부족 (유효점 {int(inside.sum())}개: {err})'
   if 'support_plane_world' not in camera:
    pan_rejections.append(depth_issue);continue
   # The reflective pan can have no native depth. Use its known height above
   # the freshly observed desk for RGB rim projection; body depth and the LCD
   # still independently determine/validate XY and heading below.
   plane=camera_plane_above_support(camera['support_plane_world'],tf,.083)
   plane_source='observed_desk_plus_model_pan_height_83mm'
  edge=center+np.c_[np.cos(np.linspace(0,2*np.pi,64)),np.sin(np.linspace(0,2*np.pi,64))]*r;ep=pixels_on_plane(edge,intr,plane);cp=pixels_on_plane([center],intr,plane)[0]
  measured_radius=float(np.mean(np.linalg.norm(ep-cp,axis=1)))
  try:cp,center=refine_pan_center(rgb,center,r,plane,intr)
  except ValueError as err:pan_rejections.append(str(err));continue
  wp=tf[:3,:3]@cp+tf[:3,3]
  if abs(measured_radius-.065)>.008:
   pan_rejections.append(f'짐판 추정 지름 {measured_radius*2000:.1f}mm가 130mm 기준과 맞지 않습니다');continue
  if np.linalg.norm(wp[:2]-seed[:2])>.20:
   pan_rejections.append('짐판 중심이 기존 저울의 탐색 범위를 벗어났습니다');continue
  matches.append((abs(measured_radius-.065),center,r,wp,measured_radius,plane_source,depth_issue))
 if not matches:raise ValueError('; '.join(dict.fromkeys(pan_rejections)))
 _,center,r,pan,measured_radius,plane_source,depth_issue=min(matches,key=lambda x:x[0])
 # The old root is only a search hint. Once the pan is observed, center the
 # body ROI on it: a moved scale's LCD can lie outside the old-root crop.
 near=valid&(np.linalg.norm(world[:,:2]-pan[:2],axis=1)<.25)&(world[:,2]>.02)&(world[:,2]<.125)
 mask=np.zeros((h,w),np.uint8);mask[pix[near,1],pix[near,0]]=255;mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8));count,labels,stats,_=cv2.connectedComponentsWithStats(mask)
 label=labels[int(center[1]),int(center[0])]
 # A few valid depths on the saturated pan form an isolated speck. It must
 # not replace the connected body/LCD region just because it covers the center.
 if label and stats[label,4]<100:label=0
 if label==0:
  candidates=[i for i in range(1,count) if stats[i,4]>100];label=min(candidates,key=lambda i:np.linalg.norm(np.array([stats[i,0]+stats[i,2]/2,stats[i,1]+stats[i,3]/2])-center)) if candidates else 0
 if label==0:raise ValueError('저울 본체와 배경을 분리하지 못했습니다')
 keep=near&(labels[pix[:,1],pix[:,0]]==label)
 # The sloped blue display identifies the asymmetric front of the existing scale.
 blue=(hsv[:,:,0]>95)&(hsv[:,:,0]<130)&(hsv[:,:,1]>90)&(hsv[:,:,2]>70)&(labels==label)
 num,bl,bs,_=cv2.connectedComponentsWithStats(blue.astype('uint8'));components=[]
 for i in range(1,num):
  use=keep&(bl[pix[:,1],pix[:,0]]==i)
  if use.sum()>=40:components.append(world[use,:2])
 direction,axis_ratio=fascia_direction(pan[:2],components)
 coarse_yaw=math.atan2(direction[1],direction[0]);initial=np.r_[pan[:2]-.043*direction,coarse_yaw]
 local=local_points(world,initial);keep&=(abs(local[:,0])<.145)&(abs(local[:,1])<.103)&(hsv[pix[:,1],pix[:,0],2]>85)
 coarse_keep=keep
 if reference is None:
  with np.load(ROOT/'registration'/'scale-cad.npz') as ref:reference=ref['points']
 keep,mask=segment_body(rgb,uv,valid,world,initial,camera,intr,reference)
 direction,heading=scale_heading_or_retained(rgb,intr,camera,pan[:2],direction,seed,mask)
 yaw=math.atan2(direction[1],direction[0]);initial=np.r_[pan[:2]-.043*direction,yaw]
 xy=pix[keep];low=xy.min(0);high=xy.max(0);contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
 mask_info={'method':'rgb_depth_grabcut_native_points','retained_points':int(keep.sum()),'removed_coarse_points':int((coarse_keep&~keep).sum()),'foreground_contours_pixels':[cv2.approxPolyDP(v,1.,True)[:,0].tolist() for v in contours if cv2.contourArea(v)>20]}
 return world[keep],initial,{'local_xy':[.043,0],'world_xy':pan[:2].tolist(),'yaw_rad':yaw},{'pan_center_world_xy_m':pan[:2].tolist(),'pan_radius_mm':measured_radius*1000,'pan_pixel':center.tolist(),'body_bbox_pixels':[*low.tolist(),*(high-low+1).tolist()],'coarse_component_bbox_pixels':stats[label,:4].tolist(),'icp_mask':mask_info,'fascia_heading_deg':math.degrees(coarse_yaw),'fascia_axis_ratio':axis_ratio,'heading_deg':math.degrees(yaw),'heading_method':heading['method'],'heading':heading,'blue_components':len(components),'pan_plane_source':plane_source,'pan_depth_issue':depth_issue,'pan_height_measured':plane_source=='observed_pan_depth'}

def measure_positions(capture,layout,targets,progress=lambda text:None,*,wrist_run=None):
 capture_layout=layout
 capture=Path(capture);meta=json.loads((capture/'metadata.json').read_text());files=sorted(capture.glob('frame-*.npz'));indices=np.linspace(0,len(files)-1,min(4,len(files))).astype(int)
 if len(indices)<3:raise ValueError('동일 세션의 RGB-D가 최소3회 필요합니다')
 frames=[];rejections=[];support_planes=[];samples=[]
 for i in indices:
  d=dict(np.load(files[i]));m=json.loads(files[i].with_suffix('.json').read_text()) if files[i].with_suffix('.json').exists() else meta
  try:
   camera=align_table(d,m);samples.append((d,m,camera,int(i)));progress(f'테이블 기준 정합 {len(samples)}/{len(indices)}')
  except ValueError as e:rejections.append(str(e))
 if len(samples)<3:raise ValueError('테이블 기준 정합 실패: '+('; '.join(rejections)))
 tf,consensus=camera_consensus([s[2] for s in samples])
 progress(f"카메라 좌표 확정 {len(consensus['accepted_indices'])}/{len(samples)}")
 reference=samples[consensus['accepted_indices'][0]]
 center,center_evidence=table_center_depth(reference[0],reference[1],tf)
 imu_reference_path=ROOT/'registration/camera-imu-reference.json'
 try:imu_reference=json.loads(imu_reference_path.read_text())
 except (OSError,ValueError):imu_reference=None
 tf,tilt,new_reference=refine_table_pose(tf,center,np.array([.45,0.,0.]),reference[1].get('imu'),imu_reference,serial=meta['serial'])
 tilt['center_observation']=center_evidence;consensus['table_center_imu']=tilt
 consensus['world_from_color']=tf.tolist()
 if new_reference:
  new_reference['captured_utc']=meta.get('host_utc');temporary=imu_reference_path.with_suffix('.tmp')
  temporary.write_text(json.dumps(new_reference,indent=2));temporary.replace(imu_reference_path)
 stationary=StationaryView(reference[0]['rgb']);cache={s[3]:s for s in samples}
 consensus['sample_frame_indices']=[s[3] for s in samples];consensus['used_frame_indices']=[];consensus['image_stability']=[]
 for i,file in enumerate(files):
  if i in cache:d,m,raw_camera,_=cache[i]
  else:
   d=dict(np.load(file));m=json.loads(file.with_suffix('.json').read_text()) if file.with_suffix('.json').exists() else meta
   raw_camera=None
  stability=stationary.check(d['rgb']);consensus['image_stability'].append(dict(frame_index=i,**stability))
  if not stability['accepted']:
   rejections.append(f'Camera view changed within burst: frame {i}');continue
  camera={**reference[2],'raw_world_from_color':raw_camera['world_from_color'] if raw_camera else None,
          'world_from_color':tf.tolist(),'camera_consensus':consensus['method'],
          'table_center_imu':tilt}
  try:
   p,uv,valid=camera_cloud(d,m);world=p@tf[:3,:3].T+tf[:3,3]
   h,w=d['rgb'].shape[:2];pix=np.clip(uv.astype(int),[0,0],[w-1,h-1]);hsv=cv2.cvtColor(d['rgb'],cv2.COLOR_RGB2HSV)[pix[:,1],pix[:,0]]
   white=valid&(hsv[:,1]<60)&(hsv[:,2]>150)&(world[:,2]>.15)&(world[:,2]<.23)&(world[:,0]>.5)&(world[:,0]<1.4)
   plane=fit_plane(world[white][::3],threshold_m=.005);n=np.asarray(plane['normal']);support=-(world[:,0]*n[0]+world[:,1]*n[1]+plane['d'])/n[2];world[:,2]-=support
   camera['support_plane_world']=plane
   frames.append((d,m,camera,world,uv,valid));support_planes.append(plane);consensus['used_frame_indices'].append(i)
  except ValueError as e:rejections.append(str(e))
 if len(frames)<3:raise ValueError('테이블 기준 정합 실패: '+('; '.join(rejections)))
 support,layout=support_update(support_planes,layout)
 poses=transforms(layout);results={};object_rejections={};entities={e['id']:e for e in layout['entities']};scale_cache={}
 def observed_scale(index):
  if index not in scale_cache:
   t=poses['scale'];hint=np.r_[t[:2,3],math.atan2(t[1,0],t[0,0])]
   try:scale_cache[index]=scale_observation(*frames[index],hint)
   except ValueError as err:scale_cache[index]=err
  value=scale_cache[index]
  if isinstance(value,ValueError):raise value
  return value
 for target in targets:
  target_rejections=[];object_rejections[target]=target_rejections
  progress(entities[target]['label']+' 위치 측정 중');e=entities[target];t=poses[target];seed=np.r_[t[:2,3],math.atan2(t[1,0],t[0,0])];ref=np.load(ROOT/'registration'/('scale-cad.npz' if e['asset']=='scale' else 'printer.npz'));parts=[];initials=[];landmarks=[];detections=[];base_parts=[];corner_parts=[]
  for frame_index,(d,m,camera,world,uv,valid) in enumerate(frames):
   if e['asset']=='scale':
    try:points,initial,landmark,det=observed_scale(frame_index);initials.append(initial);landmarks.append(landmark);detections.append(det)
    except ValueError as err:target_rejections.append(str(err));continue
   else:
    local=local_points(world,seed);bed=(342.2-e.get('state',{}).get('bed_down_mm',260))/1000
    h,w=d['rgb'].shape[:2];pix=np.clip(uv.astype(int),[0,0],[w-1,h-1]);hsv=cv2.cvtColor(d['rgb'],cv2.COLOR_RGB2HSV)[pix[:,1],pix[:,0]]
    camera_xy=np.asarray(camera['world_from_color'])[:3,3];camera_local=local_points(camera_xy[None,:],seed)[0]
    side=1 if camera_local[0]>=0 else -1;end=1 if camera_local[1]>=0 else -1
    region=valid&(abs(local[:,0])<.29)&(abs(local[:,1])<.31)
    base=region&(world[:,2]>.008)&(world[:,2]<.10)&(hsv[:,1]<80)&(hsv[:,2]<180)
    other=np.zeros(len(world),bool);mask_issue=None
    if 'scale' in poses:
     try:other=scale_exclusion(d['rgb'].shape,uv,world[:,2],observed_scale(frame_index)[3])
     except ValueError as err:mask_issue=str(err)
    foreign_count=int((base&other).sum());raw=world[base&~other][::2]
    try:body=connected_body(raw)
    except ValueError as err:target_rejections.append(str(err));continue
    corner=None;corner_issue=None
    try:corner=register_box_corner(body,seed,side,end_sign=end)
    except ValueError as err:corner_issue=str(err)
    # A rounded case or depth hole can remove a straight corner without
    # removing the 3-D body evidence. Keep that frame for the ensemble.
    base_parts.append(body);corner_parts.append(corner['initial'] if corner else None)
    if corner:initials.append(corner['initial']);landmarks.append(corner['landmark'])
    detections.append({**({k:v for k,v in corner.items() if k not in ('initial','landmark')} if corner else {}),'corner_issue':corner_issue,'base_mask':{'method':'observed_object_exclusion_and_connected_body','removed_scale_points':foreign_count,'removed_disconnected_points':len(raw)-len(body),'retained_points':len(body),'scale_mask_issue':mask_issue}})
    keep=region&(local[:,2]>.13)&(local[:,2]<.49)&(abs(local[:,2]-bed)>.02);points=world[keep]
   parts.append(points)
  try:
   if len(parts)<3:raise ValueError('반복 관측 부족: '+('; '.join(target_rejections[-3:])))
   initial=seed if not initials else np.r_[np.median(np.array(initials)[:,:2],axis=0),math.atan2(np.sin(np.array(initials)[:,2]).mean(),np.cos(np.array(initials)[:,2]).mean())]
   landmark=None if not landmarks else {'local_xy':landmarks[0]['local_xy'],'world_xy':np.median([v['world_xy'] for v in landmarks],axis=0).tolist(),'yaw_rad':float(initial[2])}
   def printer_fit(selected,start):
    corners=[corner_parts[k] for k in selected if corner_parts[k] is not None]
    corner=None
    if corners:
     c=np.asarray(corners);corner=np.r_[np.median(c[:,:2],axis=0),math.atan2(np.sin(c[:,2]).mean(),np.cos(c[:,2]).mean())]
    return register_printer(voxel(np.vstack([base_parts[k] for k in selected])),voxel(np.vstack([parts[k] for k in selected])),ref['points'],ref['normals'],start,corner=corner)
   if e['asset']=='printer':
    initial=seed;fit=printer_fit(list(range(len(parts))),initial)
   else:fit=register_planar(voxel(np.vstack(parts)),ref['points'],ref['normals'],initial,landmark=landmark)
   # Independently repeat two subsets; a single favorable fit must not silently win.
   repeats=[]
   for j in range(2):
    lm=None
    if landmarks and e['asset']!='printer':
     sample=landmarks[j::2];angles=[v['yaw_rad'] for v in sample];lm={'local_xy':sample[0]['local_xy'],'world_xy':np.median([v['world_xy'] for v in sample],axis=0).tolist(),'yaw_rad':math.atan2(np.sin(angles).mean(),np.cos(angles).mean())}
    if e['asset']=='printer':repeats.append(printer_fit(list(range(j,len(parts),2)),fit['xy_yaw']))
    else:repeats.append(register_planar(voxel(np.vstack(parts[j::2])),ref['points'],ref['normals'],fit['xy_yaw'],max_translation=.04,max_yaw_deg=8,landmark=lm))
   delta=np.array(repeats[0]['xy_yaw'])-np.array(repeats[1]['xy_yaw']);spread=np.linalg.norm(delta[:2])*1000;angle=abs(math.degrees(math.atan2(np.sin(delta[2]),np.cos(delta[2]))));fit.update(repeat_translation_mm=float(spread),repeat_yaw_deg=float(angle),repeat_checks=repeats,seed_xy_yaw=initial.tolist())
   if spread>6 or angle>3 or not all(v['accepted'] for v in repeats):fit['accepted']=False;fit['issues'].append('반복 관측 결과가 일치하지 않습니다')
   q=fit['xy_yaw'];new=np.eye(4);new[:3,:3]=Rotation.from_euler('z',q[2]).as_matrix();new[:3,3]=[q[0],q[1],t[2,3]]
   if e['asset']=='printer' and fit['accepted']:
    from paths import RUNTIME_ROOT
    if wrist_run:
     from paired_registration import measure_views, fuse_views
     views=measure_views(RUNTIME_ROOT,wrist_run,capture_layout,target)
     new,fit['registration']=fuse_views(new,views)
    else:
     from wrist_registration import fuse
     new,fit['registration']=fuse(RUNTIME_ROOT,target,new,e['state']['bed_down_mm'])
   local=np.linalg.inv(poses[e['parent']])@new if e['parent'] else new
   results[target]={'accepted':fit['accepted'],'xyz_mm':(local[:3,3]*1000).tolist(),'rpy_deg':Rotation.from_matrix(local[:3,:3]).as_euler('xyz',degrees=True).tolist(),'fit':fit,'landmark':landmark,'detections':detections,'world_xyz_m':new[:3,3].tolist(),'constraint':'XY/yaw measured; observed support Z via desk parent' if support['accepted'] else 'XY/yaw measured; support Z retained (measurement rejected)'}
  except ValueError as err:results[target]={'accepted':False,'reason':str(err)}
  result=results[target];result['pose_accepted']=result['accepted'];result['complete']=result['accepted']
  if e['asset']=='printer':
   progress(e['label']+' 베드 높이 측정 중');observations=[];errors=[]
   bed_pose=result['fit']['xy_yaw'] if result['pose_accepted'] else seed
   if wrist_run and result['pose_accepted']:
    bed_pose=[*result['world_xyz_m'][:2],bed_pose[2]]
   for d,m,camera,world,uv,valid in frames:
    try:observations.append(bed_surface(world,uv,valid,bed_pose,d['rgb'].shape))
    except ValueError as err:errors.append(str(err))
   bed=summarize_bed(observations,errors);bed['captured_utc']=meta['host_utc'];result['bed']=bed
   result['complete']=result['pose_accepted'] and bed['accepted'];result['accepted']=result['pose_accepted'] or bed['accepted']
 report={'schema':'ax4lab.position-update.v1','captured_utc':meta['host_utc'],'serial':meta['serial'],'camera_alignments':[f[2] for f in frames],'camera_consensus':consensus,'support':support,'support_planes':support_planes,'results':results,'rejected_frames':rejections,'object_rejected_frames':object_rejections,'absolute_accuracy_verified':False,'hardware_commands_sent':False}
 (capture/'measurement.json').write_text(json.dumps(report,indent=2));return report
