"""Internal object-layer mapping and conservative surface-coverage heuristic.
Not SLAM: camera poses come from measured robot FK. No visualization publishers.
"""
import json
import re
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from .grasp_fusion import _voxel, fuse_clouds


def merge_capture_clouds(captures):
    """Reuse specimen fusion before object recognition, in measured world coordinates.

    This is an internal measured scene, not the accepted object layer. Without
    a recognized object mask, keep every valid sample at the specimen resolution.
    """
    frames=[]
    for folder in captures:
        folder=Path(folder)
        meta=json.loads((folder/'metadata.json').read_text())
        with np.load(folder/'rgbd.npz') as data:
            xyz=data['xyz'];rgb=data['color']
            valid=data['mask'].astype(bool) & np.isfinite(xyz).all(axis=-1)
            valid &= xyz[...,2] > 0
            frames.append(dict(xyz=xyz[valid].copy(),color=rgb[valid].copy(),
                               target=np.ones(int(valid.sum()),bool),world_camera=meta['world_camera']))
    points,colors,_=fuse_clouds(frames)
    if not len(points):raise ValueError('No valid measured points to fuse')
    return points,colors


def surface_samples():
    """Sample a scale-sized box proxy for view scoring, not rendered geometry."""
    lo=np.array([-.135,-.095,.006]);hi=np.array([.135,.095,.083])
    points=[];normals=[]
    for axis in range(3):
        other=[i for i in range(3) if i!=axis]
        for sign in (-1,1):
            if axis==2 and sign==-1:continue # bottom is supported by table
            for a in np.linspace(lo[other[0]],hi[other[0]],12):
                for b in np.linspace(lo[other[1]],hi[other[1]],8):
                    p=np.zeros(3);p[axis]=lo[axis] if sign<0 else hi[axis]
                    p[other]=[a,b];n=np.zeros(3);n[axis]=sign
                    points.append(p);normals.append(n)
    return np.array(points),np.array(normals)


def expected_gain(points,normals,world_camera,seen):
    p=np.asarray(points);n=np.asarray(normals);cam=np.asarray(world_camera)
    camera=(p-cam[:3,3])@cam[:3,:3]
    visible=(np.sum(n*(cam[:3,3]-p),axis=1)>0)&(camera[:,2]>.07)&(camera[:,2]<.9)
    # Conservative ~60x45 degree frustum. Occlusion is NOT estimated here.
    visible &= (abs(camera[:,0])<.577*camera[:,2])&(abs(camera[:,1])<.414*camera[:,2])
    return int(np.count_nonzero(visible&~np.asarray(seen,bool)))


def fused_object(captures,world_object):
    """Per-refresh fusion. Never carry old world points across object movement."""
    t=np.asarray(world_object);points=[];colors=[]
    for folder in captures:
        folder=Path(folder)
        meta=json.loads((folder/'metadata.json').read_text())
        with np.load(folder/'rgbd.npz') as data:
            xyz=data['xyz'].reshape(-1,3);rgb=data['color'].reshape(-1,3)
            valid=np.isfinite(xyz).all(axis=1)&(xyz[:,2]>.07)&(xyz[:,2]<.9)
            w=np.asarray(meta['world_camera']);p=xyz[valid]@w[:3,:3].T+w[:3,3]
            local=(p-t[:3,3])@t[:3,:3]
            # Object envelope + 5mm tolerance. Points are measured, not CAD-filled.
            keep=(abs(local[:,0])<=.14)&(abs(local[:,1])<=.10)&(local[:,2]>.005)&(local[:,2]<.09)
            points.append(p[keep]);colors.append(rgb[valid][keep])
    if not points or not sum(len(p) for p in points):raise ValueError('No measured points in object envelope')
    return _voxel(np.concatenate(points),np.concatenate(colors),.001)


class ObjectMap:
    def __init__(self,folder):self.folder=Path(folder);self.folder.mkdir(parents=True,exist_ok=True)
    def replace(self,object_id,pose,points,colors,observed_at,revision):
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',object_id):raise ValueError('Invalid object ID')
        p=np.asarray(points);c=np.asarray(colors);t=np.asarray(pose)
        if p.ndim!=2 or p.shape[1]!=3 or c.shape!=p.shape or not len(p) or not np.isfinite(p).all() or t.shape!=(4,4) or not np.isfinite(t).all():raise ValueError('Invalid object cloud')
        path=self.folder/(object_id+'.npz');tmp=path.with_suffix('.tmp')
        with tmp.open('wb') as f:np.savez_compressed(f,points=p,colors=c,world_object=t,observed_at=observed_at,revision=revision,calibrated=False)
        tmp.replace(path)
        return str(path)


def tsdf_object(captures,world_object):
    """Open3D RGB-D TSDF fusion, 1mm voxels, 5mm truncation, metric depths.

    See https://www.open3d.org/docs/release/tutorial/pipelines/rgbd_integration.html
    This integrates poses; it does not estimate poses, loop-close or calibrate.
    """
    import open3d as o3d
    t=np.asarray(world_object)
    volume=o3d.pipelines.integration.UniformTSDFVolume(
        length=.3,resolution=300,sdf_trunc=.005,origin=[-.15,-.15,-.01],
        color_type=o3d.pipelines.integration.TSDFVolumeColorType.RGB8)
    for folder in captures:
        folder=Path(folder);meta=json.loads((folder/'metadata.json').read_text())
        with np.load(folder/'rgbd.npz') as data:
            rgb=np.ascontiguousarray(data['color'],dtype=np.uint8)
            depth=np.ascontiguousarray(data['xyz'][...,2],dtype=np.float32)
            depth[~np.isfinite(depth)|(depth<.07)|(depth>.9)]=0
        h,w=depth.shape;fx,fy,cx,cy=meta['intrinsics']
        intrinsic=o3d.camera.PinholeCameraIntrinsic(w,h,fx,fy,cx,cy)
        image=o3d.geometry.RGBDImage.create_from_color_and_depth(
            o3d.geometry.Image(rgb),o3d.geometry.Image(depth),depth_scale=1.,depth_trunc=.9,convert_rgb_to_intensity=False)
        volume.integrate(image,intrinsic,np.linalg.inv(np.asarray(meta['world_camera']))@t)
    cloud=volume.extract_point_cloud();local=np.asarray(cloud.points);colors=np.rint(np.asarray(cloud.colors)*255).astype(np.uint8)
    points=local@t[:3,:3].T+t[:3,3]
    keep=(abs(local[:,0])<=.14)&(abs(local[:,1])<=.10)&(local[:,2]>.005)&(local[:,2]<.09)
    if not keep.any():raise ValueError('TSDF contains no scale envelope surface')
    return points[keep].copy(),colors[keep].copy()
