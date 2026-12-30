"""Swept lateral extent of the B601 jaw drive at the X2D front guides."""
import numpy as np

from grasp_search_surfaces import BED_CENTER_Y

# Door edge of the fixed X2D collision mesh, in the registered body frame.
FRONT_Y = -.240
OUTSIDE_Y = FRONT_Y - .100


def entry_pose(pre, bed):
    """Line up outside the door before translating along the bed depth."""
    inward = bed.rotation()[:, 1]
    depth = inward @ (pre[:2, 3] - [bed.x, bed.y])
    entry = pre.copy()
    entry[:2, 3] += inward * (OUTSIDE_Y - BED_CENTER_Y - depth)
    return entry



# TCP-frame limits of the fixed gripper_end collision STL (metres). Unlike
# the fingertip opening, this housing does not shrink when the hand closes.
_DRIVE_CENTER = -.1152
_DRIVE_HALF = np.array([.042, .092, .041])
# Closest measured mesh edge at +/-137.8 mm, with 10 mm of lateral travel
# during the controller's lift-to-withdraw blend in the recorded right exit.
_GUIDE_LIMIT = .1278


def guide_clearances(tips, bed):
    """Extrude each housing along the bed normal in XY through the entrance."""
    tips = np.asarray(tips, dtype=float)
    x = bed.rotation()[:,0]
    basis = x @ tips[:,:2,:3]
    mid = (tips[:,:2,3] - [bed.x, bed.y]) @ x + basis[:,0] * _DRIVE_CENTER
    span = np.abs(basis) @ _DRIVE_HALF
    return _GUIDE_LIMIT - np.abs(mid) - span
