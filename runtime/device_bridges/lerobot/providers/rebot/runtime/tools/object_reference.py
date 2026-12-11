#!/usr/bin/env python3
"""Build an immutable measured scale reference from an already successful scan.

Offline only. Does not change robot TF, camera calibration, or the live scene.
"""
import argparse,hashlib,json,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.object_map import merge_capture_clouds
from rebot_vr_mock.grasp_fusion import _voxel
from rebot_vr_mock.scale_registration import planar_parameters


def build_reference(result_path,output):
    import open3d as o3d
    result=json.loads(result_path.read_text())
    if result.get('status')!='succeeded' or result.get('updated') is not True or result.get('object_id')!='scale_01':
        raise ValueError('Reference requires a successful scale_01 localization result')
    pose=np.asarray(result['world_object'],float);planar_parameters(pose)
    captures=[Path(directory)/str(i) for directory in result['evidence'] for i in range(3)]
    points,colors=merge_capture_clouds(captures)
    local=(points-pose[:3,3])@pose[:3,:3]
    # Object envelope and black gripper rejection. The unfiltered captures remain
    # the provenance; no hole filling or invented CAD surface enters the model.
    keep=(abs(local[:,0])<.145)&(abs(local[:,1])<.105)&(local[:,2]>.025)&(local[:,2]<.12)&(colors.max(1)>60)
    local,colors=_voxel(local[keep],colors[keep],.002)
    if len(local)<1000:raise ValueError('Insufficient measured reference surface')
    cloud=o3d.geometry.PointCloud(o3d.utility.Vector3dVector(local))
    cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=.012,max_nn=35))
    output.parent.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(output,points=local,colors=colors,normals=np.asarray(cloud.normals),
                        world_object=pose,source_job=result_path.parent.name,source_captures=list(map(str,captures)),
                        calibrated=False,reference_kind='measured_successful_scan')
    metadata={'source_job':result_path.parent.name,'source_result_sha256':hashlib.sha256(result_path.read_bytes()).hexdigest(),
              'reference_sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'points':len(local),
              'voxel_m':.002,'normal_radius_m':.012,'normal_max_nn':35,
              'world_object_at_reference':pose.tolist(),'placement_calibrated':False,
              'source_captures':list(map(str,captures)),
              'limitations':'Relative to the original detector pose and nominal camera extrinsics; not absolute metrology.'}
    output.with_suffix('.json').write_text(json.dumps(metadata,indent=2))
    return metadata


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--result',type=Path,required=True)
    p.add_argument('--output',type=Path,default=ROOT/'assets/cas_mwii_plus_300/registration-reference.npz')
    a=p.parse_args();print(json.dumps(build_reference(a.result,a.output)))
