#!/usr/bin/env python3
"""Fit one world CAD pose to three saved RGB-D views. No ROS/motor access."""
import argparse, json, sys, time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.tri_view import depth_metrics,select_pose,source_records,validate_cameras
from rebot_vr_mock.foundation_grasp import supported_geometry,model_candidates
from rebot_vr_mock.yolo_grasp import display_grasp
from rebot_vr_mock.grasp_search import Region

def view_hypotheses(estimator,frame,iterations):
    # Upstream may return early after depth erosion. Never reuse the last view's poses.
    estimator.poses=None
    estimator.register(K=frame['K'],rgb=frame['rgb'],depth=frame['depth'],ob_mask=frame['mask'],iteration=iterations)
    if estimator.poses is None:return []
    # A low single-view score can still be the best fit across all views.
    centered=estimator.poses.detach().cpu().numpy()
    return centered@estimator.get_tf_to_centered_mesh().cpu().numpy()

def main(argv=None, *, model=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',type=Path,nargs=3,required=True)
    for name in ('config','region','output','upstream'):parser.add_argument('--'+name,type=Path,required=True)
    a=parser.parse_args(argv)
    from foundationpose_infer import FoundationModel
    started=time.monotonic()
    model=model or FoundationModel(a.upstream, a.config)
    cfg=model.request_config(a.upstream, a.config)
    if a.output.exists():raise FileExistsError('Use a new output directory')
    a.output.mkdir(parents=True)
    frames=[]
    for folder in a.capture:
        with np.load(folder/'rgbd.npz') as data:
            rgb=np.ascontiguousarray(data['color']);xyz=data['xyz'];valid_depth=data['mask']
        meta=json.loads((folder/'registered-metadata.json').read_text())
        depth=np.where(valid_depth&np.isfinite(xyz).all(axis=-1),xyz[...,2],0).astype(np.float32)
        mask=np.load(folder/'yolo/target-mask.npy')&(depth>.001)
        if rgb.dtype!=np.uint8 or mask.shape!=depth.shape or int(mask.sum())<45:raise ValueError('Invalid/empty view mask')
        fx,fy,cx,cy=meta['intrinsics'];K=np.array([[fx,0,cx],[0,fy,cy],[0,0,1]],np.float32)
        frames.append(dict(rgb=rgb,depth=depth,mask=mask,K=K,world=np.array(meta['world_camera']),meta=meta))
    validate_cameras([f['world'] for f in frames])
    from Utils import nvdiffrast_render,draw_posed_3d_box
    import torch,cv2
    color=np.median(np.concatenate([f['rgb'][f['mask']] for f in frames]),axis=0).astype(np.uint8)
    estimator=model.for_capture(color, a.output)
    bounds=estimator.mesh_ori.bounds.copy();gl=estimator.glctx
    center_tf=estimator.get_tf_to_centered_mesh().cpu().numpy()
    hypotheses=[];rejected=[];region=Region(**json.loads(a.region.read_text())['region'])
    for view,f in enumerate(frames):
        for rank,object_camera in enumerate(view_hypotheses(estimator,f,cfg['iterations'])):
            raw=f['world']@object_camera
            try:
                world,support,geometry=supported_geometry(raw,bounds,region,
                    cfg['table_penetration_tolerance_m'],cfg['collision_margin_m'],cfg['table_bottom_range_m'])
            except ValueError as exc:
                rejected.append(dict(view=view,rank=rank,error=str(exc)));continue
            hypotheses.append(dict(source_view=view,rank=rank,object_world=world.tolist(),raw_object_world=raw.tolist(),
                table_support=support,geometry=geometry,views=[]))
    result=dict(schema='foundationpose_multiview.v1',accepted=False,physical_motion=False,
        config=cfg,region=region.dump(),sources=source_records(a.capture),mesh_bounds_m=bounds.tolist(),
        hypotheses=hypotheses,rejected_hypotheses=rejected,calibrated=False)
    def save():
        result['elapsed_s']=time.monotonic()-started
        (a.output/'result.json').write_text(json.dumps(result,indent=2))
    if not hypotheses:
        save();raise ValueError('No table-consistent CAD hypothesis from three views')
    world_poses=np.array([h['object_world'] for h in hypotheses])
    for view,f in enumerate(frames):
        camera=np.linalg.inv(f['world'])[None]@world_poses
        centered=camera@np.linalg.inv(center_tf)[None]
        H,W=f['depth'].shape
        for start in range(0,len(centered),32):
            _,rd,_=nvdiffrast_render(K=f['K'],H=H,W=W,
                ob_in_cams=torch.as_tensor(centered[start:start+32],device='cuda',dtype=torch.float32),
                context='cuda',get_normal=False,glctx=gl,mesh_tensors=estimator.mesh_tensors,use_light=True)
            for i,render in enumerate(rd.detach().cpu().numpy(),start=start):
                hypotheses[i]['views'].append(depth_metrics(render,f['depth'],f['mask']))
    save()
    selected=select_pose(hypotheses,cfg['depth_fit']);best=hypotheses[selected]
    world=np.array(best['object_world']);options=model_candidates(world,bounds,region=region,**cfg['approach'])
    if not options:raise ValueError('No CAD grasp fits jaw width')
    confidence=min(v['target_depth_coverage_within_5mm'] for v in best['views'])
    candidates=[]
    for option in options:
        tcp=np.array(option['target']);camera=np.linalg.inv(frames[-1]['world'])@tcp
        g=display_grasp(confidence,option['width_m'],camera[:3,:3],camera[:3,3])
        candidates.append(dict(grasp=g.tolist(),target=option['target'],pre=option['pre'],
            joints=frames[-1]['meta']['joints'],backend='yolo_foundationpose',
            score_semantics='minimum observed-depth coverage across three views',
            source=str(a.output.resolve()),approach={k:v for k,v in option.items() if k not in ('target','pre','width_m')}))
    for view,f in enumerate(frames):
        overlay=draw_posed_3d_box(f['K'],img=f['rgb'].copy(),ob_in_cam=np.linalg.inv(f['world'])@world,bbox=bounds)
        cv2.imwrite(str(a.output/f'view-{view}-overlay.png'),overlay[...,::-1])
    result.update(accepted=True,selected_hypothesis=selected,object_world=world.tolist(),
        geometry=best['geometry'],views=best['views'],candidate_count=len(candidates))
    save();(a.output/'candidates.json').write_text(json.dumps(candidates,indent=2))
    print(json.dumps(dict(accepted=True,views=best['views'],candidates=len(candidates),elapsed_s=result['elapsed_s']),indent=2))

if __name__=='__main__':main()
