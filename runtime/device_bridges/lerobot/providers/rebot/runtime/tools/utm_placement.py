"""Shared measured UTM placement calibration; no hardware or ROS dependency."""
import numpy as np

# 2026-12-09: move 25 mm away from the table (world -X), retaining the
# existing per-arm lateral calibration and the registered support height.
UTM_PLACE_X_OFFSET_M = -.025


def utm_placement_point(destination, side):
    if side not in ('left', 'right'):
        raise ValueError('UTM placement requires an explicitly selected arm')
    return np.array([destination.x + UTM_PLACE_X_OFFSET_M,
                     destination.y + (.010 if side == 'left' else -.010), destination.z])
