"""Three table-relative optical views and shared-pose validation; no hardware."""
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from .grasp_search import camera_rolls, look_at, rim_camera
from .foundation_grasp import validate_depth_fit, model_geometry

VIEWS=('top','front','right')

def camera_candidates(center,view,region=None):
    center=np.asarray(center,float)
    if center.shape!=(3,) or not np.isfinite(center).all() or view not in VIEWS:
        raise ValueError('Invalid three-view camera target')
    direction=np.array({'top':(0.,0.),'front':(-1.,0.),'right':(0.,-1.)}[view])
    if region is not None and region.surface is not None:
        if not region.contains(center):
            return
        direction=region.rotation()@direction
    occluded=False
    for height,angle in ((.22,35),(.20,35),(.25,35),(.22,30),(.20,45),(.18,30),(.16,30)):
        radius=0. if view=='top' else height*math.tan(math.radians(angle))
        position=center+np.r_[radius*direction,height]
        if region is not None and not region.ray_clear(center,position):
            occluded=True
            continue
        yield from camera_rolls(look_at(position,center))
    if occluded:
        camera=rim_camera(region,center,{'top':0,'front':1,'right':2}[view])
        if camera is not None:
            yield from camera_rolls(camera)


def validate_cameras(cameras):
    if len(cameras)!=3:raise ValueError('Exactly three views required')
    for i,a in enumerate(cameras):
        a=np.asarray(a)
        if a.shape!=(4,4) or not np.isfinite(a).all():raise ValueError('Invalid camera transform')
        for b in cameras[:i]:
            b=np.asarray(b);angle=np.rad2deg(np.arccos(np.clip(a[:3,2]@b[:3,2],-1,1)))
            if angle<10 or np.linalg.norm(a[:3,3]-b[:3,3])<.03:
                raise ValueError('Three distinct optical viewpoints required')

def depth_metrics(render,depth,mask):
    render=np.asarray(render);depth=np.asarray(depth);mask=np.asarray(mask,bool)&np.isfinite(depth)&(depth>0)
    if render.shape!=depth.shape or depth.shape!=mask.shape or not mask.any():raise ValueError('Invalid depth comparison')
    overlap=(render>0)&np.isfinite(render)&mask
    residual=np.abs(render[overlap]-depth[overlap])
    covered=np.count_nonzero(overlap&(np.abs(render-depth)<.005))/int(mask.sum())
    return dict(target_depth_coverage_within_5mm=float(covered),
        overlapping_depth_residual_mm=(np.quantile(residual,[.5,.9,.95])*1000).tolist() if len(residual) else None,
        observed_pixels=int(mask.sum()),render_overlap_pixels=int(overlap.sum()))

def select_pose(candidates,criteria):
    passing=[]
    for i,candidate in enumerate(candidates):
        views=candidate['views']
        if len(views)!=3:continue
        try:
            for view in views:validate_depth_fit(view,**criteria)
        except ValueError:continue
        passing.append((min(v['target_depth_coverage_within_5mm'] for v in views),
                        -max(v['overlapping_depth_residual_mm'][0] for v in views),i))
    if not passing:raise ValueError('No shared STL pose passes depth checks in all three views')
    return max(passing)[2]

def source_records(captures):
    records=[]
    for folder in captures:
        folder=Path(folder).resolve()
        hashes={f:hashlib.sha256((folder/f).read_bytes()).hexdigest()
                for f in ('rgbd.npz','registered-metadata.json','yolo/target-mask.npy')}
        records.append(dict(capture=str(folder),sha256=hashes))
    return records

def validate_sources(records,captures):
    if len(captures)!=3 or records!=source_records(captures):
        raise ValueError('Three-view capture, mask or registration changed')

def load_result(path,captures):
    result=json.loads(Path(path).read_text())
    if not result.get('accepted'):raise ValueError('Accepted three-view result required')
    validate_sources(result['sources'],captures)
    select_pose([{'views':result['views']}],result['config']['depth_fit'])
    expected=model_geometry(result['object_world'],result['mesh_bounds_m'],result['geometry']['margin_m'])
    for key in ('box_world','dimensions_m','corners_world'):
        if not np.allclose(expected[key],result['geometry'][key],atol=1e-9,rtol=0):
            raise ValueError('Three-view CAD geometry inconsistent')
    return result
