"""Inference-only adapter for upstream GraspNet on a saved RGB-D capture."""
import argparse
import json
from pathlib import Path
import sys
import time
import types

import numpy as np
import torch

from grasp_model_assets import ModelFiles
from graspnet_pipeline import prefetch_views, sample_views

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src/rebot_vr_mock'))


class GraspNetModel:
    def __init__(self, runtime):
        self.runtime = runtime.resolve()
        baseline = self.runtime/'graspnet-baseline'
        for folder in ('models', 'utils', 'pointnet2', 'knn'):
            sys.path.insert(0, str(baseline/folder))
        # Load only upstream grasp geometry, avoiding evaluation-only dependencies.
        pkg = types.ModuleType('graspnetAPI')
        pkg.__path__ = [str(self.runtime/'graspnetAPI/graspnetAPI')]
        sys.modules['graspnetAPI'] = pkg
        from graspnetAPI.grasp import GraspGroup
        from graspnet import GraspNet, pred_decode
        from collision_detector import ModelFreeCollisionDetector

        torch.set_num_threads(2)
        torch.manual_seed(0)
        self.net = GraspNet(input_feature_dim=0, num_view=300, num_angle=12, num_depth=4,
                            cylinder_radius=.05, hmin=-.02, hmax_list=[.01,.02,.03,.04],
                            is_training=False).cuda().eval()
        checkpoint_path = self.runtime/'checkpoint-rs.tar'
        self.files = ModelFiles([checkpoint_path])
        checkpoint = torch.load(checkpoint_path, map_location='cpu', weights_only=True)
        self.net.load_state_dict(checkpoint['model_state_dict'])
        self.files.verify()
        self.grasp_group = GraspGroup
        self.decode = pred_decode
        self.collision_detector = ModelFreeCollisionDetector


def infer(model, output, target_mask, yaw_samples=1, sample_tilts=False, *, overlap=True, sample_mask=None):
    with np.load(output/'rgbd.npz') as data:
        points, valid = data['xyz'], data['mask']
    xyz = points[valid]
    target_xyz = None
    inference_xyz = xyz
    if sample_mask is not None:
        # Focus only the network input. Collision detection still sees every valid point.
        roi = np.load(sample_mask)
        if roi.dtype != np.bool_ or roi.shape != valid.shape:
            raise ValueError('Invalid GraspNet sampling region')
        samples = points[roi & valid]
        if len(samples) >= 100:
            inference_xyz = samples
    if target_mask:
        from rebot_vr_mock.grasp_search import select_grasps
        mask = np.load(target_mask)
        if mask.dtype != np.bool_ or mask.shape != valid.shape:
            raise ValueError('Target mask must be bool with RGB-D image shape')
        target_xyz = points[mask & valid]
        if len(target_xyz) < 45:
            raise ValueError('Insufficient target depth points')
        lo, hi = target_xyz.min(0)-.05, target_xyz.max(0)+.05
        inference_xyz = xyz[((xyz >= lo) & (xyz <= hi)).all(1)]
    if len(xyz) < 100:
        raise RuntimeError('Insufficient depth points')
    start = time.monotonic()
    # Each inference sees the same stationary exposure in rotated optical axes.
    # Restore predictions to the original camera before target and collision checks.
    candidates = []
    before = 0
    collision = model.collision_detector(xyz, voxel_size=.005)
    tilt_samples = 5 if sample_tilts else 1
    overlap = overlap and yaw_samples * tilt_samples > 1

    def predict(view):
        rotation, sample = view
        with torch.inference_mode():
            cloud = torch.from_numpy(sample[None]).cuda()
            predictions = model.decode(model.net({'point_clouds': cloud}))
            array = predictions[0].cpu().numpy().copy()
        return rotation, array

    views = sample_views(inference_xyz, yaw_samples, sample_tilts)
    with prefetch_views(predict, views, enabled=overlap) as predictions:
        for rotation, array in predictions:
            before += len(array)
            if not len(array):
                continue
            array[:,13:16] = array[:,13:16] @ rotation
            array[:,4:13] = (rotation.T @ array[:,4:13].reshape(-1,3,3)).reshape(-1,9)
            if target_xyz is not None:
                array = select_grasps(array, target_xyz)
            if len(array):
                group = model.grasp_group(array)
                free = ~collision.detect(group, approach_dist=.05, collision_thresh=.01)
                candidates.extend(array[free])
    grasps = model.grasp_group(np.asarray(candidates).reshape(-1,17))
    if len(grasps):
        if sample_tilts:
            # Keep distinct wrist orientations until the arm-specific MTC selection.
            grasps = grasps.nms(.008, np.deg2rad(9)).sort_by_score()
        else:
            grasps = grasps.nms().sort_by_score()[:30]
    np.save(output/'grasps.npy', grasps.grasp_group_array)
    result = dict(yaw_samples=yaw_samples, tilt_samples=tilt_samples, raw_candidates=before, displayed_candidates=len(grasps), elapsed_s=time.monotonic()-start,
                  view_batch_size=1, cpu_gpu_overlap=overlap,
                  target_filtered=target_xyz is not None, target_points=len(target_xyz) if target_xyz is not None else None,
                  frame=json.loads((output/'metadata.json').read_text())['frame'], calibrated=False, executable=False,
                  note='Generic GraspNet gripper collision filter; not robot collision validation')
    (output/'result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


def main(argv=None, *, model=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--capture', type=Path, required=True)
    masks = parser.add_mutually_exclusive_group()
    masks.add_argument('--target-mask', type=Path, help='Optional bool image mask for the selected specimen')
    masks.add_argument('--sample-mask', type=Path, help='Sample this region without masking collision geometry')
    parser.add_argument("--yaw-samples", type=int, choices=(1, 12), default=1)
    parser.add_argument("--sample-tilts", action="store_true")
    parser.add_argument("--sequential-views", action="store_true", help="Disable CPU/GPU overlap for diagnostics")
    args = parser.parse_args(argv)
    if model is None:
        model = GraspNetModel(args.runtime)
    elif args.runtime.resolve() != model.runtime:
        raise ValueError('Request selects a different GraspNet runtime')
    model.files.verify()
    infer(model, args.capture, args.target_mask, args.yaw_samples, args.sample_tilts,
          overlap=not args.sequential_views, sample_mask=args.sample_mask)


if __name__ == '__main__':
    main()
