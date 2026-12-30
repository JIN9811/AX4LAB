"""RGB-D printer pose hypotheses ranked against the same observed lower case.

The color/depth foreground mask is supplied by position_measurement. A partial
rounded case need not contain two straight, connected corner lines. Upper-body
ICP can instead match internal trim, so every hypothesis is scored on the lower
case as well. A saved pose is an initial guess, never an observation or a vote.
"""
import math
import numpy as np
from scipy.spatial import cKDTree
from scipy.optimize import least_squares
from position_registration import local_points, register_planar


def front_heading(base, seed):
    """Fit the front in 3-D: its sloped skirt must not masquerade as yaw.

    XY PCA mixed surface pitch with heading whenever the visible height varied
    across the face. A robust y=a*x+b*z+c plane separates those two components.
    """
    local = local_points(np.asarray(base), seed)
    face = local[(abs(local[:, 0]) < .14) & (local[:, 1] < -.10)
                 & (local[:, 2] < .030)]
    if len(face) < 100 or np.ptp(face[:, 0]) < .18:
        return None
    a = np.c_[face[:, 0], face[:, 2], np.ones(len(face))]
    if np.linalg.matrix_rank(a) < 3:
        return None
    q = np.linalg.lstsq(a, face[:, 1], rcond=None)[0]
    for _ in range(3):
        fit = least_squares(lambda q: a@q-face[:, 1], q,
                            jac=lambda q: a.copy(), loss='soft_l1', f_scale=.001)
        q = fit.x
        keep = abs(a@q-face[:, 1]) < .003
        if keep.sum() < 100 or np.ptp(face[keep, 0]) < .18:
            return None
        a, face = a[keep], face[keep]
    return float(seed[2]+math.atan(q[0]))


def _coarse_candidates(sample, tree, seed, heading):
    """Score the same ordered hypotheses with bounded parallel tree queries."""
    hypotheses = [
        (yaw, seed+[dx, dy, yaw-seed[2]])
        for yaw in seed[2]+np.linspace(-.30, .30, 7)
        for dx in np.linspace(-.09, .09, 7)
        for dy in np.linspace(-.09, .09, 7)
    ]
    # The existing sampler can retain up to 1,199 points. Reuse one buffer
    # (at most 1.85 MB) instead of retaining every transformed candidate.
    local = np.empty((64, len(sample), 3), dtype=float)
    coarse = []
    for start in range(0, len(hypotheses), len(local)):
        batch = hypotheses[start:start+len(local)]
        for index, (_, q) in enumerate(batch):
            local[index] = local_points(sample, q)
        distances = tree.query(local[:len(batch)], workers=4)[0]
        for (yaw, q), distance in zip(batch, distances):
            cost = float(np.mean(np.minimum(distance, .020)**2))
            if heading is not None:
                angle = math.atan2(math.sin(yaw-heading), math.cos(yaw-heading))
                cost += .25*(.10*angle)**2
            coarse.append((cost, q))
    return coarse


def register_printer(base, body, reference, normals, seed, corner=None):
    base = np.asarray(base, float)
    if len(base) < 160:
        raise ValueError('프린터 하단 본체의 깊이점이 부족합니다')
    # Use the outside case, not its broad underside/interior floor. Those
    # hidden horizontal faces otherwise let a front cloud slide 5--7 cm into
    # the model while reporting a deceptively good nearest-surface score.
    outer = (abs(reference[:, 0]) > .17) | (abs(reference[:, 1]) > .17)
    lower = (reference[:, 2] < .105) & outer
    ref, normal = reference[lower], normals[lower]
    tree = cKDTree(ref)
    candidates = []
    seed = np.asarray(seed, float)
    heading = front_heading(base, seed)

    # A moved case can be outside ICP's 40 mm correspondence basin even
    # inside the existing 120 mm search window. Rank a sparse coarse grid
    # first, then run ICP once from its best surface-supported hypothesis.
    # This is numerical matching of the captured cloud, not a saved-pose vote.
    sample = base[::max(1, len(base)//600)]
    coarse = _coarse_candidates(sample, tree, seed, heading)
    coarse_seed = min(coarse, key=lambda item: item[0])[1]

    # A lowered bed and the inner shelf can be connected to the base in depth.
    # The CAD reference above contains only the outer skirt. Mask the open
    # chamber once in the observed frame so every hypothesis sees the same
    # points, even when the previous layout is displaced.
    local_base = local_points(base, coarse_seed)
    chamber = ((np.abs(local_base[:, 0]) < .15) & (np.abs(local_base[:, 1]) < .15)
               & (local_base[:, 2] > .035))
    base = base[~chamber]
    if len(base) < 160:
        raise ValueError('Insufficient exterior skirt depth points')

    def add(name, fit):
        q = fit['xy_yaw']
        local = local_points(base, q)
        distance, ids = tree.query(local)
        keep = distance < .012
        n, v = normal[ids[keep]], local[keep]
        c, s = np.cos(q[2]), np.sin(q[2])
        jac = np.c_[-c*n[:, 0]+s*n[:, 1], -s*n[:, 0]-c*n[:, 1],
                    (v[:, 1]*n[:, 0]-v[:, 0]*n[:, 1])/.15]
        eigen = np.linalg.eigvalsh(jac.T@jac/max(len(jac), 1))
        ratio = float(max(0, eigen[0])/max(eigen[-1], 1e-12))
        fitness = float(keep.mean())
        rmse = float(np.sqrt(np.mean(distance[keep]**2))*1000) if keep.any() else 1000.
        issues = list(fit.get('issues', []))
        angle_from_seed = abs(math.atan2(math.sin(q[2]-seed[2]), math.cos(q[2]-seed[2])))
        if np.any(abs(np.asarray(q)[:2]-seed[:2]) > .12) or angle_from_seed > math.radians(25):
            issues.append('현재 배치의 탐색 범위를 벗어났습니다')
        if keep.sum() < 150 or fitness < .55 or rmse > 8:
            issues.append('관측 하단 본체와 모델의 일치도가 낮습니다')
        if ratio < .003:
            issues.append('하단 본체의 위치·회전 관측이 부족합니다')
        # Equal evidence for every candidate; do not compare a large interior
        # cloud's fitness to a small exterior cloud's fitness.
        score = float(np.sqrt(np.mean(np.minimum(distance, .020)**2))*1000)
        if heading is not None:
            angle = math.atan2(math.sin(q[2]-heading), math.cos(q[2]-heading))
            score = float(np.sqrt(score**2+.25*(100*angle)**2))
        candidates.append((name, {**fit, 'accepted': not issues, 'issues': issues,
                                  'fitness': fitness, 'rmse_mm': rmse,
                                  'observability': ratio, 'points': len(base),
                                  'inlier_points': int(keep.sum())}, score))

    failures = []
    for name, points, target, ns, initial in (
        ('base_surface_icp', base, ref, normal, coarse_seed),
        ('body_surface_icp', body, reference, normals, seed),
    ):
        try:
            fit = register_planar(points, target, ns, initial, heading=heading,fixed_yaw=heading)
            add(name, fit)
        except ValueError as error:
            failures.append({'method': name, 'accepted': False, 'issues': [str(error)]})
    # A rounded corner is a fallback when the broad front is unavailable, not
    # another yaw vote capable of bending a directly observed straight face.
    if corner is not None and heading is None:
        add('depth_corner', {'xy_yaw': list(corner), 'accepted': True,
                             'issues': [], 'iterations': 0})
    accepted = [item for item in candidates if item[1]['accepted']]
    if not accepted:
        raise ValueError('프린터 RGB-D 정합 후보가 하단 본체와 일치하지 않습니다')
    name, result, _ = min(accepted, key=lambda item: item[2])
    # Partial surfaces have different CAD biases. Selecting just the lowest
    # score flips between them when scores differ by a fraction of a mm.
    # Fuse nearby hypotheses instead; never average an unrelated interior
    # match, a turned corner, or the previous saved pose into the measurement.
    best = np.asarray(result['xy_yaw'])
    consensus = []
    for method, fit, score in accepted:
        q = np.asarray(fit['xy_yaw'])
        angle = abs(math.atan2(math.sin(q[2]-best[2]), math.cos(q[2]-best[2])))
        if np.linalg.norm(q[:2]-best[:2]) <= .025 and angle <= math.radians(5):
            # A rectangular corner is approximate on a rounded case.
            weight = (.25 if method == 'depth_corner' else 1.)/max(score, 1.)**2
            consensus.append((method, q, weight))
    if len(consensus) > 1:
        weight = np.array([v[2] for v in consensus]);weight /= weight.sum()
        poses = np.array([v[1] for v in consensus])
        fused = np.r_[weight@poses[:, :2],
                      math.atan2(weight@np.sin(poses[:, 2]), weight@np.cos(poses[:, 2]))]
        add('surface_consensus', {'xy_yaw': fused.tolist(), 'issues': [],
                                 'accepted': True, 'iterations': result.get('iterations', 0)})
        if candidates[-1][1]['accepted']:
            name, result, _ = candidates[-1]
    q = np.asarray(result['xy_yaw'])
    agreement = []
    for method, fit, score in candidates:
        if method == 'surface_consensus':continue
        other = np.asarray(fit['xy_yaw'])
        angle = abs(math.atan2(math.sin(other[2]-q[2]), math.cos(other[2]-q[2])))
        if fit['accepted'] and np.linalg.norm(other[:2]-q[:2]) <= .006 and angle <= math.radians(3):
            agreement.append(method)
    result['ensemble'] = {
        'excluded_chamber_points': int(chamber.sum()),
        'method': 'rgb_depth_foreground_common_base_scoring',
        'selected': name, 'agreeing_methods': agreement,
        'fusion_sources': [v[0] for v in consensus],
        'observed_front_heading_deg': math.degrees(heading) if heading is not None else None,
        'heading_method': 'robust_3d_front_plane' if heading is not None else 'surface_icp',
        'candidates': [{'method': method, 'score_mm': score, **fit, 'issues': list(fit['issues'])}
                       for method, fit, score in candidates]+failures,
    }
    return result
