"""Post-action checks against newly observed specimen geometry, in world metres."""
from dataclasses import dataclass

import numpy as np

from .bimanual_reorient import rigid
from .foundation_grasp import validate_depth_fit


class VerificationStopped(RuntimeError):
    """End this operation at its settled pose; the object state needs attention."""


@dataclass(frozen=True)
class SpecimenMeasurement:
    center: np.ndarray
    uncertainty_m: float
    bottom_z: float | None = None
    level_error_rad: float | None = None


def cad_measurement(result):
    if result.get('accepted') is not True or result.get('held') is not True:
        raise ValueError('No accepted free-space RGB-D fit')
    validate_depth_fit(result, min_coverage=.5, max_median_mm=3.)
    pose = rigid(result['object_world'])
    bounds = np.asarray(result['mesh_bounds_m'], float)
    if bounds.shape != (2, 3) or not np.isfinite(bounds).all() or np.any(bounds[1] <= bounds[0]):
        raise ValueError('Invalid observed mesh bounds')
    center = pose[:3, :3] @ bounds.mean(0) + pose[:3, 3]
    bottom_z = center[2] - abs(pose[2, :3]) @ (bounds[1] - bounds[0]) / 2
    # Only levelness is observable for an untextured cubic specimen.
    tilt = np.arccos(np.clip(np.max(abs(pose[2, :3])), 0., 1.))
    depth_residual_m = float(result['overlapping_depth_residual_mm'][0]) / 1000
    return SpecimenMeasurement(center, depth_residual_m, float(bottom_z), float(tilt))


def observed_top(points, center, min_width):
    """Fit the visible upper surface only when depth covers a broad XY patch."""
    xy = points[:, :2] - center[:2]
    lo, hi = np.quantile(xy, [.02, .98], axis=0)
    if np.any(hi - lo < .6 * min_width):
        return None
    cell = np.floor((xy-lo)/(hi-lo)*4).astype(int)
    top = []
    for x in range(4):
        for y in range(4):
            patch = points[(cell == [x, y]).all(axis=1)]
            if len(patch) >= 5:
                top.append(np.median(patch[patch[:, 2] >= np.quantile(patch[:, 2], .85)], axis=0))
    if len(top) < 12:
        return None
    top = np.asarray(top)
    design = np.column_stack((top[:, :2] - center[:2], np.ones(len(top))))
    fit, _, rank, _ = np.linalg.lstsq(design, top[:, 2], rcond=None)
    if rank != 3 or np.max(abs(design @ fit - top[:, 2])) > .0008:
        return None
    return float(fit[2]), float(np.arctan(np.linalg.norm(fit[:2])))


def surface_measurement(points, expected, dimensions):
    """Bound the centre of a partially visible box with the known envelope."""
    points = np.asarray(points, float)
    dims = np.asarray(dimensions, float)
    if (points.ndim != 2 or points.shape[1] != 3 or len(points) < 45
            or dims.shape != (3,) or not np.isfinite(dims).all() or np.any(dims <= 0)
            or not np.isfinite(points).all()):
        raise ValueError('Insufficient segmented specimen depth')
    basis = rigid(expected)[:3, :3]
    lo, hi = np.quantile(points @ basis, [.02, .98], axis=0)
    span = hi - lo
    if np.any(span > dims + .004):
        raise ValueError('Segment does not match specimen size')
    center = basis @ ((lo + hi) / 2)
    radius = float(np.linalg.norm(np.maximum(dims - span, 0) / 2))
    top = observed_top(points, center, dims.min())
    if top is None:
        return SpecimenMeasurement(center, radius)
    height, tilt = top
    return SpecimenMeasurement(center, radius, height - abs(basis[2]) @ dims, tilt)


def classify(stage, sample, expected, *, start_z=None, support_z=None, level=False, face=None):
    center = np.asarray(sample.center, float)
    if center.shape != (3,) or not np.isfinite(center).all() or not np.isfinite(sample.uncertainty_m) or sample.uncertainty_m < 0:
        raise ValueError('Invalid measured centre or depth uncertainty')
    if stage == 'pick' and (start_z is None or not np.isfinite(start_z)):
        raise ValueError('A measured pre-lift reference is required')
    if stage == 'place' and (support_z is None or not np.isfinite(support_z)):
        raise ValueError('A finite placement surface is required')
    error = center - rigid(expected)[:3, 3]
    distance = float(np.linalg.norm(error))
    radius = sample.uncertainty_m
    metrics = dict(center_world_m=center.tolist(), error_m=error.tolist(), uncertainty_m=radius)
    def verdict(outcome, reason):
        return dict(outcome=outcome, reason=reason, **metrics)
    if stage == 'before_lift':
        if distance - radius > .012:
            return verdict('failure', 'Observed specimen is outside the expected grip before lift')
        if distance + radius > .012:
            return verdict('insufficient', 'Pre-lift specimen centre is ambiguous')
    elif stage == 'pick':
        rise = float(center[2] - start_z)
        metrics['rise_m'] = rise
        # A 50 mm lift must separate clearly from a specimen left at its source.
        if rise + radius < .035 or distance - radius > .012:
            return verdict('failure', 'Specimen did not follow the measured lift')
        if rise - radius < .035 or distance + radius > .012:
            return verdict('insufficient', 'Partial view cannot establish lift and attachment position')
    elif stage == 'place':
        xy = float(np.linalg.norm(error[:2]))
        dz = abs(float(error[2]))
        if xy - radius > .008 or dz - radius > .008:
            return verdict('failure', 'Specimen observed outside the placement tolerance')
        bottom_known = sample.bottom_z is not None and np.isfinite(sample.bottom_z)
        tilt_known = sample.level_error_rad is not None and np.isfinite(sample.level_error_rad)
        if bottom_known:
            metrics['bottom_error_m'] = sample.bottom_z - support_z
            if abs(metrics['bottom_error_m']) - radius > .006:
                return verdict('failure', 'Observed bottom is outside the support tolerance')
        if level and tilt_known:
            metrics['level_error_rad'] = sample.level_error_rad
            if sample.level_error_rad > .08:
                return verdict('failure', 'Observed specimen is tilted')
        if xy + radius > .008 or dz + radius > .008:
            return verdict('insufficient', 'Partial view cannot establish placement position')
        if not bottom_known or abs(metrics['bottom_error_m']) + radius > .006:
            return verdict('insufficient', 'View cannot establish the specimen height above support')
        if level and not tilt_known:
            return verdict('insufficient', 'Surface segmentation cannot resolve face tilt')
        if face is not None:
            return verdict('insufficient', 'Position checked; untextured mesh cannot identify the numbered face')
    else:
        raise ValueError('Unknown specimen verification stage')
    return verdict('success', 'Specimen observed at the required position')
