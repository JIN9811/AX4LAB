"""Register a D405 observation to visible fixed X2D entrance surfaces.

The datum is the existing g00_b000 outer mouth (front Y=-203 mm,
opening X=+/-163 mm), not the internal lead-screw posts or moving bed.
Only a rigid planar correction is observable here; this never changes layout
or bed revisions and never scales the point cloud to fit the opening width.
"""
import numpy as np

FRONT_Y = -.203
HALF_OPENING = .163
METHOD = 'printer_bilateral_entrance_v1'


def _single_front(groups, world_body, result, reason):
    """A lone front patch constrains depth; retain tangential position/heading."""
    observed = []
    for side, points in zip(('left', 'right'), groups):
        if len(points) < 80:
            continue
        counts, bins = np.histogram(points[:, 1], np.arange(FRONT_Y-.062, FRONT_Y+.016, .003))
        center = (bins[counts.argmax()] + bins[counts.argmax()+1]) / 2
        patch = points[abs(points[:, 1]-center) < .003]
        if len(patch) >= 80 and np.ptp(patch[:, 2]) >= .060:
            observed.append((len(patch), side, float(np.median(patch[:, 1]))))
    if not observed:
        return np.eye(4), {**result, 'reason': reason}
    _, side, front = max(observed)
    local = np.eye(4)
    local[1, 3] = FRONT_Y-front
    correction = world_body @ local @ np.linalg.inv(world_body)
    return correction, {**result, 'method': 'printer_single_front_v1', 'accepted': True,
        'observed_dof': ['y'], 'unobserved_dof': ['x', 'yaw'], 'observed_side': side,
        'translation_body_m': [0., float(local[1, 3])], 'yaw_correction_deg': 0.,
        'world_correction': correction.tolist(),
        'reason': 'Visible entrance front depth applied; retained lateral position and heading'}


def _front_fit(groups):
    rng = np.random.default_rng(0)
    best = None
    for _ in range(200):
        a, b = [p[rng.integers(len(p))] for p in groups]
        slope = (b[1] - a[1]) / (b[0] - a[0])
        intercept = a[1] - slope * a[0]
        if abs(slope) > np.tan(np.deg2rad(10)):
            continue
        masks = [abs(p[:, 1] - slope*p[:, 0] - intercept) < .0025 for p in groups]
        if min(int(m.sum()) for m in masks) < 40:
            continue
        # Equal weight for the two jambs: the nearer side has more pixels.
        score = sum(float(m.mean()) for m in masks)
        if best is None or score > best[0]:
            best = score, masks
    if best is None:
        return None
    masks = best[1]
    for _ in range(3):
        a = np.concatenate([np.c_[p[m, 0], np.ones(m.sum())] / np.sqrt(m.sum())
                            for p, m in zip(groups, masks)])
        b = np.concatenate([p[m, 1] / np.sqrt(m.sum()) for p, m in zip(groups, masks)])
        slope, intercept = np.linalg.lstsq(a, b, rcond=None)[0]
        masks = [abs(p[:, 1] - slope*p[:, 0] - intercept) < .0025 for p in groups]
        if min(int(m.sum()) for m in masks) < 40:
            return None
    return slope, intercept, [p[m] for p, m in zip(groups, masks)]


def _inner_returns(local, valid, rotation, front, bed_z):
    """Locate the two short inside walls just behind the mouth, before the posts.

    The walls are vertical. The two visible patches need not cover the same
    heights. Fit each independently so a dense near wall cannot drag the center.
    """
    points = local[valid & (local[..., 2] > bed_z+.045) & (local[..., 2] < .375)
                   & (abs(local[..., 0]) > .085) & (abs(local[..., 0]) < .26)
                   & (abs(local[..., 1] - FRONT_Y) < .10)]
    xy = points[:, :2] @ rotation.T
    depth = xy[:, 1] - front
    inner = (depth > .005) & (depth < .026)
    edges, counts, scatter = [], [], []
    for side in (-1, 1):
        x = xy[:, 0] - side*HALF_OPENING
        hist, bins = np.histogram(x[inner], np.linspace(-.06, .06, 121))
        i = np.convolve(hist, np.ones(6), mode='valid').argmax()
        patch = inner & (abs(x - (bins[i]+bins[i+6])/2) < .003)
        if (patch.sum() < 80 or np.ptp(points[patch, 2]) < .06
                or np.ptp(np.quantile(depth[patch], [.1, .9])) < .006):
            return None
        edge = float(np.median(x[patch]))
        edges.append(edge + side*HALF_OPENING)
        counts.append(int(patch.sum()))
        scatter.append(float(np.median(abs(x[patch]-edge))))
    width = edges[1]-edges[0]
    if abs(width-2*HALF_OPENING) > .008:
        return None
    return sum(edges)/2, dict(method='printer_bilateral_returns_v1',
        opening_width_m=width, return_points=counts, edge_spread_m=max(scatter))


def register_entrance(xyz, valid, world_camera, world_body, bed_z):
    """Return a full or partially observed world correction plus evidence.

    Inputs may use nominal camera geometry or a measured bed leveling. Body-
    local Z only selects fixed frame patches above the saved/measured bed;
    no new height correction is inferred.
    """
    result = dict(method=METHOD, accepted=False, observed_dof=[],
                  reference_front_y_m=FRONT_Y, reference_opening_width_m=2*HALF_OPENING)

    def fallback(reason):
        return np.eye(4), {**result, 'reason': reason}

    body_camera = np.linalg.inv(world_body) @ world_camera
    local = xyz @ body_camera[:3, :3].T + body_camera[:3, 3]
    # Exclude internal posts at Y=-175 mm. Wide side bands allow the coarse
    # D555/FK seed to be imperfect, but do not search arbitrary room planes.
    crop = (valid & np.isfinite(local).all(axis=2)
            & (abs(local[..., 0]) > .12) & (abs(local[..., 0]) < .245)
            & (local[..., 1] > FRONT_Y-.062) & (local[..., 1] < FRONT_Y+.013)
            & (local[..., 2] > bed_z+.045) & (local[..., 2] < .375))
    groups = [local[crop & (local[..., 0]*side > 0)] for side in (-1, 1)]
    if min(map(len, groups)) < 80:
        return _single_front(groups, world_body, result, 'No supported entrance front visible')
    groups = [p[::max(1, len(p)//2400)] for p in groups]
    fit = _front_fit(groups)
    if fit is None:
        return _single_front(groups, world_body, result, 'No supported entrance front visible')
    slope, intercept, patches = fit
    spans = [float(np.ptp(p[:, 2])) for p in patches]
    result['side_vertical_span_m'] = spans
    if min(spans) < .060:
        return _single_front(groups, world_body, result, 'Entrance fronts are cropped or occluded')
    yaw = -np.arctan(slope)
    c, s = np.cos(yaw), np.sin(yaw)
    rotation = np.array([[c, -s], [s, c]])
    patches = [np.c_[p[:, :2] @ rotation.T, p[:, 2]] for p in patches]
    low = max(float(np.min(p[:, 2])) for p in patches)
    high = min(float(np.max(p[:, 2])) for p in patches)
    edges = []
    for z in np.arange(low, high-.019, .020):
        bands = [p[(p[:, 2] >= z) & (p[:, 2] < z+.020)] for p in patches]
        if min(map(len, bands)) >= 12:
            edges.append([np.quantile(bands[0][:, 0], .97), np.quantile(bands[1][:, 0], .03)])
    front = intercept*c
    returns = _inner_returns(local, valid, rotation, front, bed_z)
    if returns is not None:
        center, evidence = returns
        # The rounded transition to the short returns biases the least-squares
        # depth. Use equal-weight face medians after heading is known.
        front = float(np.mean([np.median(p[:, 1]) for p in patches]))
        result.update(evidence, shared_height_bins=len(edges))
        lateral = True
    elif len(edges) < 3:
        return _single_front(groups, world_body, result, 'Insufficient entrance front height')
    else:
        edges = np.asarray(edges)
        widths = edges[:, 1] - edges[:, 0]
        center, width = float(np.median(edges.mean(axis=1))), float(np.median(widths))
        scatter = np.median(abs(edges-np.median(edges, axis=0)), axis=0)
        spread = float(max(scatter))
        result.update(opening_width_m=width, edge_spread_m=spread, shared_height_bins=len(edges))
        # A partly obscured lip can jump between two X modes. Preserve the
        # depth/yaw fit only if an edge stays stable and every span fits.
        lateral = spread <= .005
        if (abs(width-2*HALF_OPENING) > .035 or
                (not lateral and (min(scatter) > .005 or np.any(abs(widths-2*HALF_OPENING) > .035)))):
            return fallback('Entrance edges do not match the fixed opening')
    translation = np.array([-center, FRONT_Y-front])
    if np.linalg.norm(translation) > .06 or abs(yaw) > np.deg2rad(10):
        return fallback('Entrance fit exceeds the coarse observation envelope')
    if not lateral:
        translation[0] = 0.
    local_correction = np.eye(4)
    local_correction[:2, :2] = rotation
    local_correction[:2, 3] = translation
    correction = world_body @ local_correction @ np.linalg.inv(world_body)
    result.update(accepted=True, observed_dof=['x', 'y', 'yaw'],
                  unobserved_dof=[],
                  translation_body_m=translation.tolist(), yaw_correction_deg=float(np.rad2deg(yaw)),
                  world_correction=correction.tolist(),
                  reason='Both fixed entrance sides and their inner edges observed')
    if not lateral:
        result.update(method='printer_bilateral_front_v1', observed_dof=['y','yaw'],
                      unobserved_dof=['x'],
                      reason='Both fixed fronts observed; retained lateral position due to unstable inner edge')
    return correction, result
