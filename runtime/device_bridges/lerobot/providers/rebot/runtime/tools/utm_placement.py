"""Shared measured UTM placement calibration; no hardware or ROS dependency."""
import numpy as np

# Specimen center relative to the registered platen, away from the table (world -X).
UTM_PLACE_X_OFFSET_M = -.025
UTM_TABLE_REGRASP_X_OFFSET_M = -.008


def utm_placement_point(destination, side, *, table_regrasp_axis=None):
    if side not in ('left', 'right'):
        raise ValueError('UTM placement requires an explicitly selected arm')
    # A direct table pickup retains the same calibration as a direct scale pickup.
    offset = UTM_TABLE_REGRASP_X_OFFSET_M if table_regrasp_axis in ('x', 'y') else UTM_PLACE_X_OFFSET_M
    return np.array([destination.x + offset,
                     destination.y + (.010 if side == 'left' else -.010), destination.z])
