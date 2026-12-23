"""Tabletop constrained point-to-plane ICP. No ROS, camera or motor access.

Correspondence/update objective: Open3D ICP/robust-kernel tutorials. Closest
CAD points/normals for synthetic tests: Open3D RaycastingScene. Physical runs
use a measured reference cloud, SciPy KDTree and Open3D-estimated normals.
This implementation optimizes only
X/Y/yaw with SciPy soft-L1, keeping the existing table support convention.
CAD and hand-eye are approximate; fit residuals are not absolute accuracy.
"""
import math
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial import cKDTree
from .grasp_fusion import _voxel
from .scale_scene import validated_pose

METHOD='fused_cloud_model_icp_v1'


class RegistrationRejected(ValueError):
    def __init__(self,reason,diagnostics):
        super().__init__(reason);self.diagnostics=diagnostics


def planar_parameters(pose):
    pose=np.asarray(pose,float)
    if pose.shape!=(4,4) or not np.isfinite(pose).all():raise ValueError('Invalid seed pose')
    yaw=math.atan2(pose[1,0],pose[0,0])
    checked=validated_pose(pose[0,3],pose[1,3],yaw,pose[2,3])
    if not np.allclose(pose,checked,atol=1e-6):raise ValueError('Nonplanar seed pose')
    return np.array([pose[0,3],pose[1,3],yaw])


def initial_pose(detections):
    """Detector medoid initializes ICP; it is never used as a final fallback."""
    poses=[]
    for d in detections:
        if d.get('detected'):
            poses.append(np.asarray(d['world_scale'],float))
    if not poses:raise ValueError('No detector initialization; prior scene retained')
    q=np.array([planar_parameters(p) for p in poses])
    angle=q[:,None,2]-q[None,:,2]
    angle=np.arctan2(np.sin(angle),np.cos(angle))
    distance=np.linalg.norm(q[:,None,:2]-q[None,:,:2],axis=2)+.1*abs(angle)
    return poses[int(np.argmin(distance.sum(axis=1)))].copy()


def local_points(points,q):
    c,s=math.cos(q[2]),math.sin(q[2]);r=np.array([[c,-s,0],[s,c,0],[0,0,1]])
    return (points-np.array([q[0],q[1],0.]))@r



class MeshSurface:
    def __init__(self,path):
        import open3d as o3d
        self.o3d=o3d
        with np.load(path) as data:
            if 'points' in data:
                self.points=data['points'].copy();self.normals=data['normals'].copy()
                if self.points.shape!=self.normals.shape or self.points.ndim!=2 or self.points.shape[1]!=3 or len(self.points)<200 or not np.isfinite(self.points).all() or not np.isfinite(self.normals).all():raise ValueError('Invalid measured reference')
                self.tree=cKDTree(self.points);self.kind='measured_reference';return
            self.kind='approximate_CAD'
            vertices=[];faces=[];offset=0
            for i in range(len(data.files)//3):
                v=data[f'{i}_v'];f=data[f'{i}_f']
                vertices.append(v);faces.append(f+offset);offset+=len(v)
        self.scene=o3d.t.geometry.RaycastingScene(nthreads=1)
        self.scene.add_triangles(o3d.core.Tensor(np.concatenate(vertices).astype(np.float32)),
                                 o3d.core.Tensor(np.concatenate(faces).astype(np.uint32)))

    def nearest(self,points):
        if hasattr(self,'tree'):
            distance,ids=self.tree.query(points)
            return self.points[ids],self.normals[ids],distance
        result=self.scene.compute_closest_points(self.o3d.core.Tensor(np.asarray(points,np.float32)),nthreads=1)
        target=result['points'].numpy().astype(float);normals=result['primitive_normals'].numpy().astype(float)
        return target,normals,np.linalg.norm(points-target,axis=1)


def residual_and_jacobian(points,q,target,normals):
    local=local_points(points,q);c,s=math.cos(q[2]),math.sin(q[2])
    residual=np.sum((local-target)*normals,axis=1)
    jac=np.c_[-c*normals[:,0]+s*normals[:,1],
              -s*normals[:,0]-c*normals[:,1],
              local[:,1]*normals[:,0]-local[:,0]*normals[:,1]]
    return residual,jac


def validate_registration(result):
    """Shared acceptance contract for offline worker and scene consumer."""
    if result.get('method')!=METHOD or result.get('detected') is not True:
        raise ValueError('Registration did not succeed')
    planar_parameters(result['world_scale'])
    metrics=result['registration']
    if metrics.get('converged') is not True:raise ValueError('Model registration did not converge')
    for key in ['fitness','inlier_rmse_m','observability_ratio','translation_correction_m','yaw_correction_rad','source_rank_ratio']:
        if not math.isfinite(metrics[key]) or metrics[key]<0:raise ValueError('Invalid registration metrics')
    if not .65<=metrics['fitness']<=1. or metrics['inlier_rmse_m']>.006:
        raise ValueError('Insufficient Model surface agreement')
    if not .002<=metrics['observability_ratio']<=1.:
        raise ValueError('Unobservable tabletop pose')
    extent=np.asarray(metrics['source_extent_m'],float)
    if extent.shape!=(3,) or not np.isfinite(extent).all() or np.any(extent<[.10,.08,.015]):
        raise ValueError('Insufficient observed object coverage')
    if not .001<=metrics['source_rank_ratio']<=1.:
        raise ValueError('Unobservable measured surface geometry')
    if type(metrics['inlier_points']) is not int or metrics['inlier_points']<200:raise ValueError('Insufficient registration points')
    if metrics['translation_correction_m']>.04 or metrics['yaw_correction_rad']>math.radians(20):
        raise ValueError('Registration exceeds local initialization range')


def register_cloud(points,mesh_path,seed):
    points=np.asarray(points,float)
    if points.ndim!=2 or points.shape[1]!=3 or not np.isfinite(points).all():raise ValueError('Invalid cloud')
    initial=planar_parameters(seed);local=local_points(points,initial)
    # Exclude tabletop and distant clutter; preserve a 4 cm initialization margin.
    keep=(abs(local[:,0])<.175)&(abs(local[:,1])<.135)&(local[:,2]>.015)&(local[:,2]<.12)
    points=points[keep]
    if len(points)<200:raise ValueError('Insufficient measured object surface')
    points,_=_voxel(points,np.zeros_like(points),.002)
    if len(points)<200:raise ValueError('Insufficient independent surface points')
    surface=MeshSurface(mesh_path);q=initial.copy()
    lower=initial-[.04,.04,math.radians(20)];upper=initial+[.04,.04,math.radians(20)]
    before=surface.nearest(local_points(points,q))[2];converged=False
    for iteration in range(60):
        target,normals,distance=surface.nearest(local_points(points,q))
        usable=distance<.020
        if usable.sum()<200:raise ValueError('Insufficient reference correspondences')
        p=points[usable];t=target[usable];n=normals[usable]
        fit=least_squares(lambda a:residual_and_jacobian(p,a,t,n)[0],q,
                          jac=lambda a:residual_and_jacobian(p,a,t,n)[1],
                          bounds=(lower,upper),loss='soft_l1',f_scale=.003,
                          x_scale=[.1,.1,1.],max_nfev=20,ftol=1e-9,gtol=1e-9,xtol=1e-9)
        delta=fit.x-q;q=fit.x
        if np.linalg.norm(delta[:2])<2e-5 and abs(delta[2])<2e-4:
            converged=True;break
    target,normals,distance=surface.nearest(local_points(points,q));inlier=distance<.008
    if inlier.sum()<200:raise ValueError('Insufficient final reference correspondences')
    _,jac=residual_and_jacobian(points[inlier],q,target[inlier],normals[inlier])
    jac[:,2]/=.1  # compare yaw at a 10 cm lever arm with metric translations
    eigenvalues=np.linalg.eigvalsh(jac.T@jac/len(jac))
    ratio=float(max(0,eigenvalues[0])/max(eigenvalues[-1],1e-12))
    # Reference normals alone can make a flat measured patch appear observable.
    # Check actual inlier source geometry independently, including vertical span.
    observed=local_points(points[inlier],q)
    extent=np.percentile(observed,95,axis=0)-np.percentile(observed,5,axis=0)
    covariance_eigenvalues=np.linalg.eigvalsh(np.cov(observed,rowvar=False))
    source_rank=float(max(0,covariance_eigenvalues[0])/max(covariance_eigenvalues[-1],1e-12))
    result=dict(detected=True,method=METHOD,world_scale=validated_pose(*q).tolist(),
                seed_world_scale=np.asarray(seed).tolist(),placement_calibrated=False,pose_accuracy_verified=False,
                registration=dict(fitness=float(inlier.mean()),inlier_rmse_m=float(np.sqrt(np.mean(distance[inlier]**2))),
                                  source_extent_m=extent.tolist(),source_rank_ratio=source_rank,
                                  inlier_points=int(inlier.sum()),measured_points=len(points),observability_ratio=ratio,
                                  translation_correction_m=float(np.linalg.norm(q[:2]-initial[:2])),
                                  yaw_correction_rad=float(abs(q[2]-initial[2])),iterations=iteration+1,
                                  converged=converged,
                                  initial_median_distance_m=float(np.median(before)),final_median_distance_m=float(np.median(distance)),
                                  constraint='tabletop_X_Y_yaw',model=surface.kind))
    try:validate_registration(result)
    except ValueError as error:raise RegistrationRejected(str(error),result) from error
    return result
