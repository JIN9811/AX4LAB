#!/usr/bin/env python3
"""Virtual job replay: no ROS import, camera access, CAN or robot processes.
Motion planning is a deterministic test double, NOT a physical feasibility test.
Optional saved RGB-D data exercises the actual detector and map fusion.
"""
import argparse
import json
from pathlib import Path
import sys
import time
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.object_localization import validate_request,run_localization
from rebot_vr_mock.object_map import ObjectMap,tsdf_object,surface_samples,merge_capture_clouds
from object_register import register_captures

class VirtualScanner:
    def __init__(self,output,replay):
        self.output=output;self.replay=replay;self.seen=set();self.sequence=[]
    def event(self,phase,**data):
        with (self.output/'events.jsonl').open('a') as f:f.write(json.dumps(dict(time=time.time(),phase=phase,**data))+'\n')
    def check(self):
        if (self.output/'cancel').exists():raise RuntimeError('Cancelled')
    def candidates(self):return [{'side':s,'view':v} for v in range(4) for s in ('right','left')]
    def plan(self,c):
        # Explicit virtual fixture: right is closer initially; view 0 is occluded.
        cost=(1 if c['side']=='right' else 3)+c['view']*.1
        return {'candidate':c,'cost':cost,'virtual_plan':True}
    def execute(self,plan):
        self.check();self.sequence.append(plan['candidate']);self.event('virtual_move',candidate=plan['candidate'])
    def observe(self,c):
        if c['view']==0:return None
        if self.replay:
            captures=sorted(self.replay.glob('view-*'))
            if len(captures)<3:raise ValueError('Replay requires at least three saved view-* captures')
            return {'captures':[str(p) for p in captures]}
        pose=np.eye(4);pose[:3,3]=[.67,-.32,0]
        return {'world_scale':pose.tolist(),'capture_time':time.time(),'synthetic':True}
    def commit(self,observations):
        result=observations[-1]
        if self.replay:
            paths=result['captures'];points,colors=merge_capture_clouds(paths)
            cloud=self.output/'world-cloud.npz';np.savez_compressed(cloud,points=points,colors=colors,source_captures=paths)
            result=register_captures({'captures':paths},cloud,ROOT/'assets/cas_mwii_plus_300/registration-reference.npz')
            pose=np.array(result['world_scale']);points,colors=tsdf_object(paths,pose)
        else:
            pose=np.array(result['world_scale'])
            points,_=surface_samples();points=points+pose[:3,3];colors=np.full(points.shape,220,dtype=np.uint8)
        self.check()
        path=ObjectMap(self.output/'map').replace('scale_01',pose,points,colors,result['capture_time'],self.output.name)
        (self.output/'scene.json').write_text(json.dumps({'visible_objects':[{'id':'scale_01','world_object':pose.tolist()}],'pointcloud_visible':False,'simulation':True},indent=2))
        return {'status':'succeeded','updated':True,'simulation':True,'physical_updated':False,
                'world_object':pose.tolist(),'internal_map':path,'virtual_views':len(observations),'unique_capture_batches':1 if self.replay else len(observations),
                'replay_batch_reused':bool(self.replay and len(observations)>1),'multiview_physical_validated':False,'motion_planning':'test_double',
                'perception':'recorded_rgbd_detector_seed_cloud_registration' if self.replay else 'synthetic_fixture',
                'display':'registered_objects_only','selected_sequence':self.sequence,'placement_calibrated':False}

def main():
    p=argparse.ArgumentParser();p.add_argument('--request',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--replay',type=Path);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    try:result=run_localization(VirtualScanner(a.output,a.replay),validate_request(json.loads(a.request.read_text())))
    except Exception as e:result={'status':'cancelled' if (a.output/'cancel').exists() else 'failed','updated':False,'simulation':True,'error':str(e)}
    (a.output/'result.json').write_text(json.dumps(result,indent=2))

if __name__=='__main__':main()
