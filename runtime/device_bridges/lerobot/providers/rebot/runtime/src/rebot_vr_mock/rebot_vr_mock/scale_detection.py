"""Experimental MWII PLUS RGB-D geometry detector. No motor/ROS access.
Uses natural blue control fascia + metric circular pan; no fiducial tags.
Thresholds are engineering gates, not calibrated probabilities/uncertainties.
"""
import math
import cv2
import numpy as np
from .scale_scene import validated_pose

def detect_scale(rgb,xyz,world_camera):
    rgb=np.asarray(rgb);xyz=np.asarray(xyz);w=np.asarray(world_camera,float)
    if rgb.shape!=xyz.shape or xyz.ndim!=3 or xyz.shape[2]!=3 or w.shape!=(4,4) or not np.isfinite(w).all():raise ValueError('Invalid RGB-D capture')
    if not np.allclose(w[3],[0,0,0,1]) or not np.allclose(w[:3,:3].T@w[:3,:3],np.eye(3),atol=1e-5) or np.linalg.det(w[:3,:3])<.99:raise ValueError('Invalid camera transform')
    world=xyz@w[:3,:3].T+w[:3,3]
    valid=np.isfinite(xyz).all(2)&(xyz[:,:,2]>.07)&(xyz[:,:,2]<.9)&(world[:,:,0]>0)&(world[:,:,0]<.9)&(abs(world[:,:,1])<.45)
    hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
    blue=((hsv[:,:,0]>95)&(hsv[:,:,0]<125)&(hsv[:,:,1]>120)&(hsv[:,:,2]>70)&valid&(world[:,:,2]>.02)&(world[:,:,2]<.12)).astype('uint8')
    count,labels,stats,_=cv2.connectedComponentsWithStats(blue)
    panels=[]
    for i in range(1,count):
        x,y,bw,bh,area=stats[i]
        if area<250 or x==0 or y==0 or x+bw>=rgb.shape[1] or y+bh>=rgb.shape[0]:continue
        q=world[labels==i];center=np.median(q,axis=0)
        vals,axes=np.linalg.eigh(np.cov(q[:,:2].T));local=(q[:,:2]-center[:2])@axes
        lo,hi=np.percentile(local,[2,98],axis=0);extent=hi-lo
        if .018<extent[0]<.090 and .085<extent[1]<.190:
            # LCD/reflections make blue pixel density asymmetric. Use the
            # metric fascia envelope center, not the median pixel location.
            center[:2]+=axes@((lo+hi)/2)
            panels.append({'center':center,'bbox':[int(x),int(y),int(bw),int(bh)],'pixels':int(area)})
    # Closed/partial image edges are checked in metric XY, not accepted by pixel size alone.
    edges=cv2.Canny(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),40,100)
    contours,_=cv2.findContours(edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_NONE)
    edge_v,edge_u=np.nonzero((edges>0)&valid&(world[:,:,2]>.06)&(world[:,:,2]<.12))
    edge_xyz=world[edge_v,edge_u]
    matches=[]
    for contour in contours:
        if len(contour)<60:continue
        uv=contour[:,0,:]
        if (uv[:,0]<=1).any() or (uv[:,1]<=1).any() or (uv[:,0]>=rgb.shape[1]-2).any() or (uv[:,1]>=rgb.shape[0]-2).any():continue
        use=valid[uv[:,1],uv[:,0]];q=world[uv[:,1],uv[:,0]]
        use&=(q[:,2]>.06)&(q[:,2]<.12);q=q[use]
        if len(q)<60:continue
        fit=np.linalg.lstsq(np.c_[2*q[:,:2],np.ones(len(q))],np.sum(q[:,:2]**2,axis=1),rcond=None)[0]
        center=fit[:2];radius=math.sqrt(max(0,fit[2]+center@center))
        if abs(radius-.065)>.006:continue
        # Silver rim edges fragment in RGB. Gather metric-consistent fragments
        # around the seed circle, then validate the combined angular support.
        for _ in range(3):
            support=abs(np.linalg.norm(edge_xyz[:,:2]-center,axis=1)-radius)<.005
            q=edge_xyz[support]
            if len(q)<60:break
            fit=np.linalg.lstsq(np.c_[2*q[:,:2],np.ones(len(q))],np.sum(q[:,:2]**2,axis=1),rcond=None)[0]
            center=fit[:2];radius=math.sqrt(max(0,fit[2]+center@center))
        if len(q)<60:continue
        radial=np.linalg.norm(q[:,:2]-center,axis=1)-radius;rmse=float(np.sqrt(np.mean(radial**2)))
        angles=np.arctan2(q[:,1]-center[1],q[:,0]-center[0]);bins=np.unique(np.floor((angles+np.pi)/(2*np.pi)*24).astype(int))
        if abs(radius-.065)>.006 or rmse>.004 or np.std(q[:,2])>.008 or len(bins)<14:continue
        for panel in panels:
            direction=center-panel['center'][:2];distance=float(np.linalg.norm(direction))
            if abs(distance-.104)>.015:continue
            direction/=distance;yaw=math.atan2(direction[1],direction[0])
            # Two independent datum estimates should agree before averaging.
            from_pan=center-.043*direction;from_panel=panel['center'][:2]+.061*direction
            origin=(from_pan+from_panel)/2
            try:t=validated_pose(float(origin[0]),float(origin[1]),yaw)
            except ValueError:continue
            score=rmse+abs(radius-.065)+abs(distance-.104)
            matches.append({'score':score,'world_scale':t.tolist(),'pan_center_xy':center.tolist(),'pan_radius_m':radius,'circle_rmse_m':rmse,'pan_edge_height_std_m':float(np.std(q[:,2])),'edge_angular_bins':len(bins),'panel_pan_distance_m':distance,'panel_bbox':panel['bbox'],'pan_edge_pixels':np.c_[edge_u[support],edge_v[support]].tolist()})
    matches.sort(key=lambda c:c['score'])
    if not matches:return {'detected':False,'reason':'No unambiguous blue fascia + 130mm pan geometry','panel_candidates':len(panels)}
    best=matches[0]
    for other in matches[1:]:
        delta=np.linalg.norm(np.array(best['world_scale'])[:2,3]-np.array(other['world_scale'])[:2,3])
        if other['score']<=best['score']+.004 and delta>.02:return {'detected':False,'reason':'Multiple distinct plausible scale poses'}
    return dict(best,detected=True,method='blue_fascia_metric_pan_v1',placement_calibrated=False,pose_accuracy_verified=False)

def consistent_detections(results):
    if len(results)<3 or not all(r.get('detected') for r in results):raise ValueError('Need three successful observations')
    poses=np.array([r['world_scale'] for r in results]);xy=poses[:,:2,3];yaw=np.arctan2(poses[:,1,0],poses[:,0,0])
    mean_yaw=math.atan2(np.sin(yaw).mean(),np.cos(yaw).mean())
    yaw_error=np.arctan2(np.sin(yaw-mean_yaw),np.cos(yaw-mean_yaw))
    spread=float(np.max(np.linalg.norm(xy-xy.mean(0),axis=1)))
    if spread>.008 or abs(yaw_error).max()>math.radians(5):raise ValueError('Inconsistent pose across captures')
    result=dict(results[-1]);result['world_scale']=validated_pose(*xy.mean(0),mean_yaw).tolist()
    result.update(observations=len(results),repeatability_spread_m=spread,yaw_spread_rad=float(abs(yaw_error).max()))
    return result
