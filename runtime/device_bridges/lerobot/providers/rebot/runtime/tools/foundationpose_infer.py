#!/usr/bin/env python3
"""Official FoundationPose on one saved YOLO RGB-D capture.

Produces CAD geometry and world TCP alternatives for existing MoveIt preflight.
No ROS, camera or motor interfaces. Failed fits produce no executable candidates.
"""
import argparse
import hashlib
import json
import copy
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory

import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from grasp_model_assets import ModelFiles, verify_checkout
from rebot_vr_mock.foundation_grasp import supported_geometry,model_candidates,validate_depth_fit
from rebot_vr_mock.yolo_grasp import display_grasp
from rebot_vr_mock.grasp_search import Region


class FoundationModel:
    """Immutable pose initialization shared by single-view and three-view registrations."""

    def __init__(self, upstream, config):
        self.upstream = upstream.resolve()
        self.config = json.loads(config.read_text())
        cfg = self.config
        verify_checkout(self.upstream, cfg['upstream_commit'])
        self.mesh_path = (config.parent / Path(cfg['mesh']).expanduser()).resolve()
        expected = {self.upstream/name: digest for name, digest in cfg['weights_sha256'].items()}
        expected[self.mesh_path] = cfg['mesh_sha256']
        self.files = ModelFiles(expected)
        for path, digest in expected.items():
            if self.files.digests[path] != digest:
                raise ValueError(f'FoundationPose asset hash differs: {path}')
        if not 0 < cfg['mesh_scale_to_m'] <= 1:
            raise ValueError('Invalid mesh scale')
        sys.path.insert(0, str(self.upstream))
        from estimater import FoundationPose, ScorePredictor, PoseRefinePredictor
        from Utils import dr, set_seed
        import torch, trimesh
        torch.set_num_threads(2)
        set_seed(0)
        mesh = trimesh.load(self.mesh_path, force='mesh')
        mesh.apply_scale(cfg['mesh_scale_to_m'])
        if not (np.isfinite(mesh.vertices).all() and np.all(mesh.extents > .001) and np.all(mesh.extents < .15)):
            raise ValueError('Invalid scaled mesh dimensions')
        gl = dr.RasterizeCudaContext()
        with TemporaryDirectory(prefix='rebot-foundationpose-') as debug:
            self.template = FoundationPose(mesh.vertices, mesh.vertex_normals, mesh=mesh,
                scorer=ScorePredictor(), refiner=PoseRefinePredictor(), glctx=gl, debug=0, debug_dir=debug)
            # The pinned upstream exports a scratch OBJ. Registration operates on mesh tensors.
            Path(self.template.mesh_path).unlink()
            self.template.mesh_path = None
        # Torch must receive the upstream NumPy float64 diameter as a Python scalar.
        self.template.diameter = float(self.template.diameter)
        self.files.verify()

    def request_config(self, upstream, config):
        cfg = json.loads(config.read_text())
        model_keys = ('mesh', 'mesh_sha256', 'mesh_scale_to_m', 'weights_sha256', 'upstream_commit')
        if upstream.resolve() != self.upstream or any(cfg[k] != self.config[k] for k in model_keys):
            raise ValueError('Request selects different FoundationPose assets')
        verify_checkout(self.upstream, cfg['upstream_commit'])
        self.files.verify()
        if not 1 <= cfg['iterations'] <= 10:
            raise ValueError('Invalid iteration count')
        return cfg

    def for_capture(self, color, output):
        from Utils import make_mesh_tensors, set_seed
        set_seed(0)
        # Registration writes hypotheses, scores and tracking state into the estimator.
        # Only a fresh shallow copy sees those writes. Both networks and the rotation
        # grid stay resident, while mesh appearance and debug output belong to this capture.
        estimator = copy.copy(self.template)
        estimator.mesh_ori = self.template.mesh_ori.copy()
        estimator.mesh = self.template.mesh.copy()
        colors = np.tile(np.r_[color, 255], (len(estimator.mesh.vertices), 1))
        estimator.mesh_ori.visual.vertex_colors = colors
        estimator.mesh.visual.vertex_colors = colors
        estimator.mesh_tensors = make_mesh_tensors(estimator.mesh)
        estimator.refiner.last_trans_update = None
        estimator.refiner.last_rot_update = None
        debug = output/'debug'
        debug.mkdir(parents=True, exist_ok=True)
        estimator.debug_dir = str(debug)
        return estimator


def main(argv=None, *, model=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--capture',type=Path,required=True)
    p.add_argument('--mask',type=Path,required=True)
    p.add_argument('--config',type=Path,default=ROOT/'config/foundationpose.json')
    p.add_argument('--region',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--upstream',type=Path,required=True)
    p.add_argument('--held',action='store_true',help='Observe a held specimen without tabletop projection or grasp generation')
    a=p.parse_args(argv)
    init_start=time.monotonic()
    model=model or FoundationModel(a.upstream, a.config)
    cfg=model.request_config(a.upstream, a.config)
    a.mesh=model.mesh_path
    a.mesh_scale=cfg['mesh_scale_to_m'];a.iterations=cfg['iterations']
    region=Region(**json.loads(a.region.read_text())['region'])
    init_s=time.monotonic()-init_start
    if a.output.exists():raise FileExistsError('Use a new output directory to preserve previous evidence')
    a.output.mkdir(parents=True)
    with np.load(a.capture/'rgbd.npz') as data:
        rgb=np.ascontiguousarray(data['color']);xyz=data['xyz'];valid_depth=data['mask']
    meta=json.loads((a.capture/'registered-metadata.json').read_text())
    mask=np.load(a.mask)
    assert rgb.dtype==np.uint8 and rgb.shape==xyz.shape and mask.shape==rgb.shape[:2]
    assert mask.dtype==bool and mask.sum()>=45
    depth=np.where(valid_depth&np.isfinite(xyz).all(axis=-1),xyz[...,2],0).astype(np.float32)
    mask=mask&(depth>.001)
    fx,fy,cx,cy=meta['intrinsics'];K=np.array([[fx,0,cx],[0,fy,cy],[0,0,1]],np.float32)
    world_camera=np.asarray(meta['world_camera'],dtype=float)
    assert fx>0 and fy>0 and np.isfinite(K).all()
    assert np.allclose(world_camera[3],[0,0,0,1])
    from Utils import draw_posed_3d_box,nvdiffrast_render
    import torch,cv2
    if not mask.any():
        raise ValueError('Target mask has no valid depth')
    color=np.median(rgb[mask],axis=0).astype(np.uint8)
    started=time.monotonic()
    estimator=model.for_capture(color, a.output)
    mesh=estimator.mesh_ori;bounds=mesh.bounds.copy();gl=estimator.glctx
    init_s+=time.monotonic()-started;start=time.monotonic()
    object_camera=estimator.register(K=K,rgb=rgb,depth=depth,ob_mask=mask,iteration=a.iterations)
    inference_s=time.monotonic()-start
    if getattr(estimator, 'scores', None) is None:
        raise ValueError('No FoundationPose registration survived depth filtering')
    assert np.isfinite(object_camera).all() and np.allclose(object_camera[3],[0,0,0,1])
    R=object_camera[:3,:3]
    assert np.allclose(R.T@R,np.eye(3),atol=1e-4) and np.isclose(np.linalg.det(R),1,atol=1e-4)
    raw_object_camera=object_camera.copy();raw_object_world=world_camera@object_camera
    np.save(a.output/'raw-object-in-camera.npy',raw_object_camera)
    np.save(a.output/'raw-object-in-world.npy',raw_object_world)
    from rebot_vr_mock.held_visual import observation_pose
    if a.held:
        object_world,table_support=observation_pose(raw_object_world,bounds,held=True,
            tolerance_m=cfg.get('table_penetration_tolerance_m',0.))
    else:
        object_world,table_support,geometry=supported_geometry(raw_object_world,bounds,region,
            cfg.get('table_penetration_tolerance_m',0.),cfg['collision_margin_m'],cfg['table_bottom_range_m'])
    object_camera=np.linalg.inv(world_camera)@object_world
    # Depth acceptance is evaluated on the corrected pose, not the raw pose.
    # Renderer uses FoundationPose's internally centred mesh.
    centered_pose=object_camera@np.linalg.inv(estimator.get_tf_to_centered_mesh().cpu().numpy())
    H,W=depth.shape
    rr,rd,_=nvdiffrast_render(K=K,H=H,W=W,ob_in_cams=torch.as_tensor(centered_pose[None],device='cuda',dtype=torch.float32),
        context='cuda',get_normal=False,glctx=gl,mesh_tensors=estimator.mesh_tensors,use_light=True)
    render_rgb=rr[0].detach().cpu().numpy();render_depth=rd[0].detach().cpu().numpy()
    rendered=render_depth>0;overlap=rendered&mask
    residual=np.abs(render_depth[overlap]-depth[overlap])
    covered=np.count_nonzero(overlap&(np.abs(render_depth-depth)<.005))/int(mask.sum())
    corners=np.array([[x,y,z] for x in bounds[:,0] for y in bounds[:,1] for z in bounds[:,2]])
    world_corners=corners@object_world[:3,:3].T+object_world[:3,3]
    overlay=draw_posed_3d_box(K,img=rgb.copy(),ob_in_cam=object_camera,bbox=bounds)
    tint=rgb.astype(float);tint[rendered]=.5*tint[rendered]+.5*render_rgb[rendered]*255
    cv2.imwrite(str(a.output/'box-overlay.png'),overlay[...,::-1])
    cv2.imwrite(str(a.output/'mesh-overlay.png'),tint.clip(0,255).astype(np.uint8)[...,::-1])
    cv2.imwrite(str(a.output/'input-rgb.png'),rgb[...,::-1])
    cv2.imwrite(str(a.output/'yolo-mask.png'),mask.astype(np.uint8)*255)
    np.save(a.output/'render-depth.npy',render_depth)
    np.save(a.output/'object-in-camera.npy',object_camera)
    np.save(a.output/'object-in-world.npy',object_world)
    transformed=mesh.copy();transformed.apply_transform(object_world);transformed.export(a.output/'mesh-world.ply')
    result=dict(schema='foundationpose_grasp.v1',physical_motion=False,executable=False,held=a.held,
        review_required=True,ground_truth_available=False,
        capture=str(a.capture.resolve()),mask=str(a.mask.resolve()),mesh=str(a.mesh.resolve()),
        mesh_sha256=model.files.digests[a.mesh],mesh_scale_to_m=a.mesh_scale,
        mesh_bounds_m=bounds.tolist(),
        mesh_faces=len(mesh.faces),mesh_vertices=len(mesh.vertices),mesh_dimensions_m=mesh.extents.tolist(),
        mesh_rgb=color.tolist(),iterations=a.iterations,initialization_s=init_s,inference_s=inference_s,
        world_camera=world_camera.tolist(),object_camera=object_camera.tolist(),object_world=object_world.tolist(),
        region=region.dump(),raw_object_camera=raw_object_camera.tolist(),raw_object_world=raw_object_world.tolist(),table_support=table_support,
        world_bounds=[world_corners.min(0).tolist(),world_corners.max(0).tolist()],
        yolo_mask_pixels=int(mask.sum()),render_overlap_pixels=int(overlap.sum()),
        silhouette_iou=float(overlap.sum()/np.count_nonzero(rendered|mask)),
        target_depth_coverage_within_5mm=float(covered),
        overlapping_depth_residual_mm=None if not len(residual) else np.quantile(residual,[.5,.9,.95]).__mul__(1000).tolist(),
        model_score=float(estimator.scores[0].item()),
        caveats=['Model score is not a calibrated success probability.',
                 'Observed depth agreement is not independent pose ground truth.',
                 'TPMS symmetries and the black marked face are not resolved by an untextured STL.',
                 'CAD hand-eye XY/yaw remains uncalibrated.'])
    result.update(upstream_commit=cfg['upstream_commit'],config=cfg,
        rgbd_sha256=hashlib.sha256((a.capture/'rgbd.npz').read_bytes()).hexdigest(),
        metadata_sha256=hashlib.sha256((a.capture/'registered-metadata.json').read_bytes()).hexdigest())
    # Preserve diagnostics even for rejected fits, but never emit old candidates.
    (a.output/'result.json').write_text(json.dumps(result,indent=2))
    validate_depth_fit(result,**cfg['depth_fit'])
    if a.held:
        result['accepted']=True
        (a.output/'result.json').write_text(json.dumps(result,indent=2))
        print(json.dumps(dict(held=True,accepted=True,inference_s=inference_s)))
        return
    choices=model_candidates(object_world,bounds,region=region,**cfg['approach'])
    confidence=json.loads((a.mask.parent/'detection.json').read_text())['confidence']
    candidates=[]
    for choice in choices:
        target=np.array(choice['target']);camera_tcp=np.linalg.inv(world_camera)@target
        g=display_grasp(confidence,choice['width_m'],camera_tcp[:3,:3],camera_tcp[:3,3])
        candidates.append(dict(grasp=g.tolist(),target=choice['target'],pre=choice['pre'],
            joints=meta['joints'],source=str(a.capture.resolve()),backend='yolo_foundationpose',
            approach={k:v for k,v in choice.items() if k not in ('target','pre','width_m')}))
    if not candidates:raise ValueError('No model-based grasp fits jaw width')
    result.update(accepted=True,geometry=geometry,candidate_count=len(candidates))
    (a.output/'result.json').write_text(json.dumps(result,indent=2))
    (a.output/'candidates.json').write_text(json.dumps(candidates,indent=2))
    print(json.dumps({k:result[k] for k in ['accepted','candidate_count','inference_s','silhouette_iou','target_depth_coverage_within_5mm','overlapping_depth_residual_mm']},indent=2))


if __name__=='__main__':main()
