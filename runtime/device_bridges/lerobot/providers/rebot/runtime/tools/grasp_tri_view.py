"""Three-view capture on the existing selected-arm MoveIt path."""
import json
from pathlib import Path
import numpy as np
from rebot_vr_mock.tri_view import camera_candidates,load_result

ROOT=Path(__file__).resolve().parents[1]

class TriViewCapture:
    def capture_three_views(self):
        self.multiview_result=None
        self.multiview_candidates=[]
        center=None
        for index,view in enumerate(('top','front','right')):
            self.pick_check()
            if index:
                self.phase='SCAN_MOVE';self.detail=f'{self.side}: {view} view {index+1}/3'
                for camera in camera_candidates(center,view,region=getattr(self,'region',None)):
                    self.pick_check();target=camera@np.linalg.inv(self.tcp_camera)
                    plan=self.preview_one(target)
                    if plan.error_code.val==1 and plan.trajectory.joint_trajectory.points:
                        self.execute(target,self.pick_right);self.settle(self.pick_right);break
                else:raise RuntimeError(f'No reachable {view} camera pose; three-view scan incomplete')
            self.phase='CAPTURE';self.detail=f'Capturing {view} view {index+1}/3';self.publish()
            folder=self.capture(index,infer=False,defer_analysis=True)
            self.add_capture(folder,index,estimate_pose=False)
            detected=self.capture_frames[-1]['detection']
            if not detected.get('detected'):raise RuntimeError(f'Specimen not detected in {view} view')
            if index==0:center=np.array(detected['world_center'],float)
            self.log('THREE_VIEW_CAPTURE',index=index,view=view,center=center.tolist(),source=str(folder))
        self.run_multiview_inference()

    def run_multiview_inference(self):
        folders=[Path(f['source']) for f in self.capture_frames]
        if len(folders)!=3:raise RuntimeError('Exactly three current captures required')
        output=self.run_dir/'foundationpose-multiview'
        self.phase='FOUNDATIONPOSE';self.detail='Checking one STL pose against all three RGB-D views';self.publish()
        try:
            self.subprocess([str(self.a.foundation_runtime/'venv/bin/python'),str(ROOT/'tools/foundationpose_multiview.py'),
                '--capture',*[str(p) for p in folders],'--config',str(self.a.foundation_config),
                '--region',str(self.run_dir/'yolo-region.json'),'--output',str(output),
                '--upstream',str(self.a.foundation_runtime/'FoundationPose')],120)
        except RuntimeError as exc:
            if (output/'result.json').exists():
                result=json.loads((output/'result.json').read_text())
                scored=[h for h in result.get('hypotheses',[]) if len(h.get('views',[]))==3]
                if scored:
                    best=max(scored,key=lambda h:min(v['target_depth_coverage_within_5mm'] for v in h['views']))
                    cover=[round(v['target_depth_coverage_within_5mm']*100,1) for v in best['views']]
                    raise RuntimeError(f'Three-view STL validation failed; best coverages {cover}%; see {output}/result.json') from exc
            raise
        self.multiview_result=load_result(output/'result.json',folders)
        self.multiview_candidates=json.loads((output/'candidates.json').read_text())
        self.log('THREE_VIEW_ACCEPTED',views=self.multiview_result['views'],result=str(output/'result.json'))
        self.infer_fused()
