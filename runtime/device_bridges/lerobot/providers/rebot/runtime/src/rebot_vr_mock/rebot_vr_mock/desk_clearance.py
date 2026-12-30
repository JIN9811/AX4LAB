"""One-sided collision margin for the desk edge facing the robot bench."""
import numpy as np

FRONT_CLEARANCE_M = 0.010


def desk_front_box(asset, vertices):
    """Local solid for box-only planners, within the existing collision envelope."""
    if asset == 'foamboard':
        lo, hi = vertices.min(axis=0), vertices.max(axis=0)
    elif asset == 'desk':
        # Fill just the straight front lip. The mesh keeps the curved corners,
        # open space underneath, legs and hardware in MoveIt.
        front = vertices[np.isclose(vertices[:, 1], vertices[:, 1].min(), atol=1e-6, rtol=0)]
        lo, hi = front.min(axis=0), front.max(axis=0)
        hi[1] = -0.300
    else:
        return None
    if (hi <= lo).any():
        return None
    return (lo + hi) / 2, hi - lo


def desk_front_vertices(asset, vertices, faces):
    """Handle both the original and already padded collision archives.

    Tabletop local -Y and apron local -X both point toward world -X.
    Use the top triangles to separate the rounded rim from the frame and
    mounting hardware in the combined MoveIt mesh. Never move the rear face.
    """
    if asset == 'desk':
        axis, nominal = 1, -0.300
        top = np.isclose(vertices[:, 2], vertices[:, 2].max(), atol=1e-6, rtol=0)
        rim = np.zeros(len(vertices), dtype=bool)
        rim[faces[top[faces].any(axis=1)]] = True
        front = rim & (vertices[:, axis] < 0)
    elif asset == 'foamboard':
        # The existing 10 mm collision slab is centred on the 5 mm apron.
        axis, nominal = 0, -0.005
        front = vertices[:, axis] < 0
    else:
        return vertices
    if not front.any() or not np.isclose(vertices[front, axis].min(), nominal, atol=1e-6, rtol=0):
        return vertices
    result = vertices.copy()
    result[front, axis] -= FRONT_CLEARANCE_M
    return result
