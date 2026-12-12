#!/usr/bin/env python3
"""Offline measured-cloud or TSDF fusion from a capture manifest; no ROS."""
import argparse,json,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.object_map import tsdf_object,merge_capture_clouds

def main():
    p=argparse.ArgumentParser();p.add_argument('--manifest',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--method',choices=['measured','tsdf'],default='tsdf');a=p.parse_args()
    m=json.loads(a.manifest.read_text())
    if a.method=='measured':
        points,colors=merge_capture_clouds(m['captures'])
        details=dict(method='grasp_fusion.fuse_clouds',voxel_m=.0004,
                     registration='measured_joint_FK_nominal_CAD_no_ICP',source_captures=m['captures'])
    else:
        points,colors=tsdf_object(m['captures'],m['world_object'])
        details=dict(world_object=m['world_object'],method='Open3D_UniformTSDFVolume',voxel_m=.001,sdf_trunc_m=.005)
    tmp=a.output.with_suffix('.tmp')
    with tmp.open('wb') as f:np.savez_compressed(f,points=points,colors=colors,**details)
    tmp.replace(a.output)
    print(json.dumps({'points':len(points),'output':str(a.output)}))
if __name__=='__main__':main()
