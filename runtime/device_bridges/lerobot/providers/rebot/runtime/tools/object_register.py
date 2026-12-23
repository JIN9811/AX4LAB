#!/usr/bin/env python3
"""Saved multiview cloud -> measured reference pose. No ROS, camera, motor, or scene publication."""
import argparse,json,sys,time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.scale_registration import initial_pose,register_cloud,RegistrationRejected
from rebot_vr_mock.scale_detection import detect_scale


def register_captures(manifest,cloud,mesh):
    captures=[Path(p) for p in manifest['captures']]
    if not captures or len(set(p.resolve() for p in captures))!=len(captures):raise ValueError('Empty or duplicated captures')
    detections=[];metadata=[]
    for folder in captures:
        meta=json.loads((folder/'metadata.json').read_text());metadata.append(meta)
        path=folder/'scale-detection.json'
        if path.exists():detection=json.loads(path.read_text())
        else:
            with np.load(folder/'rgbd.npz') as d:detection=detect_scale(d['color'],d['xyz'],meta['world_camera'])
        detections.append(detection)
    seed=initial_pose(detections)
    with np.load(cloud) as data:
        expected=[str(p) for p in captures]
        if 'source_captures' not in data or data['source_captures'].tolist()!=expected:
            raise ValueError('Fused cloud provenance does not match capture manifest')
        points=data['points']
    result=register_cloud(points,mesh,seed)
    views=[]
    for meta in metadata:
        cam=np.asarray(meta['world_camera'])
        if all(np.linalg.norm(cam[:3,3]-v[:3,3])>.01 or
               np.arccos(np.clip((np.trace(cam[:3,:3]@v[:3,:3].T)-1)/2,-1,1))>np.deg2rad(5) for v in views):views.append(cam)
    result.update(capture_time=max(m['time'] for m in metadata),observations=len(captures),distinct_views=len(views),
                  source_captures=list(map(str,captures)),cloud=str(cloud))
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--manifest',type=Path,required=True);p.add_argument('--cloud',type=Path,required=True)
    p.add_argument('--mesh',type=Path,default=ROOT/'assets/cas_mwii_plus_300/registration-reference.npz');p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();start=time.monotonic()
    try:result=register_captures(json.loads(a.manifest.read_text()),a.cloud,a.mesh)
    except Exception as error:
        result={'detected':False,'method':'fused_cloud_model_icp_v1','error':str(error)}
        if isinstance(error,RegistrationRejected):result['rejected_candidate']=error.diagnostics
    result['processing_s']=time.monotonic()-start
    a.output.write_text(json.dumps(result,indent=2));print(json.dumps(result))
    return 0 if result['detected'] else 1

if __name__=='__main__':raise SystemExit(main())
