"""One camera-to-table frame per stationary D555 registration burst."""
from itertools import combinations
import numpy as np
from scipy.spatial.transform import Rotation


def camera_consensus(alignments, *, minimum=3):
    """Reject inconsistent edge fits before fusing any object point clouds.

    Fit from this burst only, so relocating the camera requires no old-pose
    assumption. Discard inconsistent pose fits. StationaryView separately establishes
    which raw exposures can share the newly estimated frame. No object ICP acceptance threshold is relaxed.
    """
    poses = np.asarray([a['world_from_color'] for a in alignments], dtype=float)
    if len(poses) < minimum or poses.shape[1:] != (4, 4) or not np.isfinite(poses).all():
        raise ValueError('D555 camera: at least three finite table registrations required')
    rotations = Rotation.from_matrix(poses[:, :3, :3])
    translation = np.linalg.norm(poses[:, None, :3, 3]-poses[None, :, :3, 3], axis=-1)
    angle = np.array([np.rad2deg((rotation.inv()*rotations).magnitude()) for rotation in rotations])
    compatible = (translation <= .012) & (angle <= 1.)
    members = None
    for size in range(len(poses), minimum-1, -1):
        groups = [list(g) for g in combinations(range(len(poses)), size)
                  if compatible[np.ix_(g, g)].all()]
        if groups:
            members = min(groups, key=lambda g: float(translation[np.ix_(g, g)].sum()))
            break
    if members is None:
        raise ValueError('D555 camera: table-frame estimates disagree; keep camera stationary with table edges visible')
    result = np.eye(4)
    result[:3, :3] = rotations[members].mean().as_matrix()
    result[:3, 3] = np.median(poses[members, :3, 3], axis=0)
    report = dict(method='fresh_table_frame_burst_consensus_v1',
        accepted_indices=members, rejected_indices=[i for i in range(len(poses)) if i not in members],
        translation_spread_mm=float(translation[np.ix_(members, members)].max()*1000),
        rotation_spread_deg=float(angle[np.ix_(members, members)].max()),
        world_from_color=result.tolist())
    return result, report


class StationaryView:
    """Reuse burst geometry only for frames whose observed camera view stayed put."""
    def __init__(self, rgb):
        import cv2
        self.gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        self.corners = cv2.goodFeaturesToTrack(self.gray, 150, .01, 12)

    def check(self, rgb):
        import cv2
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        if gray.shape != self.gray.shape or self.corners is None or len(self.corners) < 40:
            return dict(accepted=False, reason='Insufficient common camera image features')
        points, status, error = cv2.calcOpticalFlowPyrLK(self.gray, gray, self.corners, None)
        if points is None or status is None or error is None:
            return dict(accepted=False, reason='Camera image features could not be followed')
        good = (status[:, 0] > 0) & (error[:, 0] < 20) & np.isfinite(points).all(axis=(1, 2))
        if good.sum() < 40:
            return dict(accepted=False, reason='Camera image features could not be followed')
        flow = np.linalg.norm(points[good]-self.corners[good], axis=2)
        displacement = float(np.quantile(flow, .90))
        return dict(accepted=displacement <= 1.5, flow90_px=displacement,
                    matched_features=int(good.sum()))
