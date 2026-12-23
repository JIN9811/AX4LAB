"""Prepare a post-test removal plan from recorded experiment and UTM feedback."""
import argparse
import json
import math
from pathlib import Path
import time

import numpy as np


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def recovery_context(test, observation, samples, *, required_clearance_m, now):
    """Require matching test evidence, a post-test specimen observation and a stable open UTM."""
    if (not all(isinstance(test.get(key), str) and test[key].strip() for key in ('experiment_id', 'specimen_id'))
            or test.get('status') != 'completed'
            or not all(_number(test.get(key)) for key in ('started_at', 'completed_at'))
            or not 0 < test['started_at'] < test['completed_at'] <= now):
        raise ValueError('A completed UTM experiment with ordered timestamps and specimen ID is required')
    observed_at = observation.get('captured_at')
    if (any(observation.get(key) != test[key] for key in ('experiment_id', 'specimen_id'))
            or observation.get('surface') != 'utm_platen' or not _number(observed_at)
            or not test['completed_at'] < observed_at <= now or now - observed_at > 120.):
        raise ValueError('Observe the same specimen on the lower platen after the test')
    if not _number(required_clearance_m) or required_clearance_m <= 0:
        raise ValueError('A positive specimen and gripper clearance is required')
    if len(samples) < 2:
        raise ValueError('Two recent live UTM gap samples are required')

    stamps, gaps, centers, revisions = [], [], [], []
    for sample in samples[-2:]:
        utm, stamp = sample.get('utm') or {}, sample.get('timestamp')
        if (not _number(stamp) or not observed_at <= stamp <= now or now - stamp > 5.
                or utm.get('mode') != 'serial' or utm.get('serial_connected') is not True
                or utm.get('serial_calibrated') is not True or utm.get('applied') is not True):
            raise ValueError('Use fresh, calibrated UTM serial feedback applied to MoveIt')
        contacts = utm.get('contacts') or {}
        low, high = (np.asarray(contacts.get(key), dtype=float) for key in ('lower', 'upper'))
        gap = utm.get('gap_mm')
        if (low.shape != (3,) or high.shape != (3,) or not np.isfinite([low, high]).all()
                or not _number(gap) or gap < 0
                or np.linalg.norm(low[:2] - high[:2]) > .002
                or abs(high[2] - low[2] - gap / 1000.) > .001):
            raise ValueError('UTM gap disagrees with the applied platen geometry')
        stamps.append(stamp)
        gaps.append(high[2] - low[2])
        centers.append(low)
        revisions.append(utm.get('layout_revision'))
    if (type(revisions[-1]) is not int or revisions[0] != revisions[1]
            or observation.get('layout_revision') != revisions[-1]
            or not np.allclose(centers[0], centers[1], atol=.001, rtol=0)):
        raise ValueError('UTM geometry or workcell revision changed after observation')
    if stamps[1] - stamps[0] < .4 or abs(gaps[1] - gaps[0]) > .0005:
        raise ValueError('Upper platen has not reached a stationary gap')
    if min(gaps) < required_clearance_m:
        raise ValueError('Upper platen clearance is insufficient for the observed specimen and gripper')
    return dict(experiment_id=test['experiment_id'], specimen_id=test['specimen_id'],
                layout_revision=revisions[-1], lower_platen_m=centers[-1].tolist(), gap_m=min(gaps),
                observed_at=observed_at, feedback_at=stamps[-1])


def plan_recovery(node, test, observation, samples, *, required_clearance_m, preview_object,
                  scene, joints, destination, candidates, now=None, planner=None):
    """Plan removal from UTM and placement on the table in a private MoveIt scene."""
    context = recovery_context(test, observation, samples, required_clearance_m=required_clearance_m,
                               now=time.time() if now is None else now)
    region = node.region
    if (region.surface != 'utm_platen' or node.surface_revision != context['layout_revision']
            or not np.allclose([region.x, region.y, region.z], context['lower_platen_m'], atol=.001, rtol=0)
            or region.ceiling is None or not math.isclose(region.ceiling, context['gap_m'], abs_tol=.001)):
        raise ValueError('The collision-planning support must match the verified UTM geometry')
    if not candidates:
        raise ValueError('No post-test grasp candidate on the UTM platen')
    if destination.surface != 'table':
        raise ValueError('Choose the registered table as the post-test drop-off')
    center = np.asarray(context['lower_platen_m'])[:2]
    for candidate in candidates:
        carry = np.asarray(candidate['carry']['position'], dtype=float)
        if (carry.shape != (3,) or not np.isfinite(carry).all()
                or np.linalg.norm(carry[:2] - center) <= region.size / 2):
            raise ValueError('The carry target must clear the lower platen footprint')
    if planner is None:
        from graspnet_mtc_pick import plan_segments
        planner = plan_segments
    index, paths, report = planner(
        node, 'transfer', preview_object=preview_object, measured_start=joints, scene_override=scene,
        supports=(destination,), source_support={'id': 'qm100t_fixed', 'z': region.z},
        destination_support={'id': 'table_top', 'z': destination.z}, candidates=candidates)
    return context, index, paths, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('record', type=Path, help='JSON with test, observation, samples, required_clearance_m and now')
    args = parser.parse_args()
    print(json.dumps(recovery_context(**json.loads(args.record.read_text())), indent=2))


if __name__ == '__main__':
    main()
