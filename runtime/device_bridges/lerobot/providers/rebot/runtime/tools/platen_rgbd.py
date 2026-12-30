"""Resolve D405 depth fragments at one visible specimen/platen boundary."""
import numpy as np


def uncertain_edge(clusters, floor):
    """A reason to request a second stationary exposure, never to clear a collision."""
    if not clusters:
        return False
    has_edge = False
    for body in clusters:
        if not 45 <= len(body) <= 760 or not np.isfinite(body).all():
            return False
        height = body[:, 2] - floor
        if height.min() > .007 or height.max() > .030:
            return False
        if np.ptp(height) < .006:
            # The stripe along a jaw can span only a few millimetres
            # vertically. Ask for the same stationary second exposure
            # when the points trace a long, narrow non-planar edge.
            long, short = np.linalg.svd(body[:, :2] - body[:, :2].mean(0),
                                         compute_uv=False) / np.sqrt(len(body))
            if np.ptp(height) < .004 or height.max() > .013 or long < .006 or short > .0015:
                return False
        centered = body - body.mean(axis=0)
        normal = np.linalg.svd(centered, full_matrices=False)[2][-1]
        # Narrow blown-out strips can deviate by only half a millimetre.
        # This changes the stationary recapture decision only.
        has_edge |= np.percentile(np.abs(centered @ normal), 90) >= .0005
    return bool(has_edge)


def highlight_edges(region, points, valid, color, target, within, components):
    """Return component indices for a shared optical edge, never grasp pixels.

    Connected components in XYZ can split a single disparity ramp several
    times. Group only touching pixels, then check both sides of that boundary
    in the original, registered RGB-D image before considering grasp seeds.
    """
    from scipy import ndimage

    if (not components or region.surface != 'utm_platen' or not region.circle
            or valid.ndim != 2 or valid.dtype != bool or color.shape != valid.shape + (3,)
            or color.dtype != np.uint8 or len(points) != np.count_nonzero(valid)
            or not isinstance(target, np.ndarray) or target.dtype != bool
            or target.shape != (len(points),) or target.sum() < 45):
        return set()
    pixels = np.flatnonzero(valid)
    height = np.full(valid.shape, np.nan)
    height.flat[pixels] = points[:, 2] - region.z
    part = np.zeros_like(valid)
    part.flat[pixels] = target
    floor = np.zeros_like(valid)
    floor.flat[pixels] = region.contains_xy(points) & ~target
    floor &= np.abs(height) <= .003
    image = np.zeros_like(valid)
    for ids in components:
        image.flat[pixels[within[ids]]] = True
    # A single missing disparity column at a colour transition may split
    # the image too. Close horizontal holes for labelling only.
    joined = image | ndimage.binary_closing(image, structure=np.ones((1, 3), bool))
    labels, _ = ndimage.label(joined, structure=np.ones((3, 3), bool))
    labels[~image] = 0
    groups = []
    for i, ids in enumerate(components):
        # A single component can be continuous in 3-D despite small holes
        # in its image. Merge tags transitively without filling those pixels.
        tags = set(labels.flat[pixels[within[ids]]])
        group = {i}
        for prior, members in groups.copy():
            if tags.intersection(prior):
                tags.update(prior)
                group.update(members)
                groups.remove((prior, members))
        groups.append((tags, group))
    result = set()
    for _, group in groups:
        ids = within[np.concatenate([components[i] for i in group])]
        if len(ids) > 760 or target[ids].any():
            continue
        y, x = np.unravel_index(pixels[ids], valid.shape)
        radius = np.linalg.norm(points[ids, :2] - [region.x, region.y], axis=1)
        near_rim = np.median(radius) >= region.size / 3 and np.max(radius) <= region.size / 2
        if (_shared_ramp(points[ids], y, x, part, floor, height, color, near_rim=near_rim)
                or _floating_highlight(points[ids], points[target], y, x, part, floor, valid, color)):
            result.update(group)
    return result


def _floating_highlight(body, specimen, y, x, part, floor, valid, color):
    """Identify a false stereo match above an independently visible top.

    Require agreement in both frames. In world XY the measured top must
    continue directly under the entire fragment. In the camera the fragment
    must belong to the same clipped highlight as the metal floor, off the
    silhouette, surrounded by missing disparity. Never use it as a contact.
    """
    from scipy import ndimage
    from scipy.spatial import cKDTree

    top = np.percentile(specimen[:, 2], 95)
    if (not 45 <= len(body) <= 110 or np.ptp(y) > 8 or np.ptp(x) > 20
            or body[:, 2].min() < top + .010 or body[:, 2].max() > top + .040
            or np.ptp(body[:, 2]) < .010 or np.max(np.ptp(body[:, :2], axis=0)) > .020):
        return False
    surface = specimen[np.abs(specimen[:, 2]-top) < .005, :2]
    if len(surface) < 100 or cKDTree(surface).query(body[:, :2])[0].max() > .002:
        return False
    footprint = np.zeros_like(part)
    footprint[y, x] = True
    ring = ndimage.binary_dilation(footprint, iterations=3) & ~footprint
    if not part[ring].any() or np.mean(~valid[ring]) < .50:
        return False
    white = (color.min(2) >= 205) & (color.max(2) >= 248) & ~part
    labels, _ = ndimage.label(white, np.ones((3, 3), bool))
    counts = np.bincount(labels[y, x], minlength=2)
    patch = counts[1:].argmax() + 1
    return bool(counts[patch] >= .95 * len(body)
                and np.count_nonzero((labels == patch) & floor) >= 5 * len(body))


def _continuous_highlight(cols, part, height, color):
    """Distinguish a dip below the 6 mm segmentation cutoff from a hole."""
    span = np.arange(cols.min(), cols.max() + 1)
    if len(span) <= len(cols) + 1:
        return True
    # The two sides must belong to the same clipped band. Never interpolate
    # missing disparity, cross a visible plate gap, or join distinct bodies.
    gap = np.setdiff1d(span, cols)
    if (part[span].any() or not np.isfinite(height[span]).all()
            or color[span].min() < 230 or color[span].max(axis=1).min() < 248
            or np.any(height[gap] <= .003) or np.any(height[gap] > .006)):
        return False
    changes = np.abs(height[gap, None] - height[gap[:, None] + [-1, 1]])
    if np.all(changes <= .002):
        return True
    # A clipped band can cross the cutoff on a steeper shoulder. Only
    # accept one such crossing, with a measured trough that rises back
    # into the same highlight. Never accept a step inside the trough.
    if len(gap) < 3 or np.ptp(gap) != len(gap)-1:
        return False
    z = height[gap[0]-1:gap[-1]+2]
    shoulder = np.diff(z)
    return bool(np.max(changes) <= .003 and np.sum(changes > .002) == 1
                and np.max(np.abs(np.diff(height[gap]))) <= .002
                and z[0] <= .008 and z[-1] <= .008
                and np.all(shoulder[:z.argmin()] <= .0003)
                and np.all(shoulder[z.argmin():] >= -.0003))


def _silhouette_ramp(y, x, part, height, color, *, bright_strip=False):
    """Follow one rising stereo edge to the interior of the colour mask.

    Near the rim some scanlines end on missing disparity. Require fully
    measured neighbouring rows from the plate all the way to the tall face.
    A second surface with its own front or rear depth edge breaks this test.
    """
    rows = np.unique(y)
    if len(rows) < (12 if bright_strip else 16) or np.ptp(x) > 12 or len(x) > 6 * len(rows):
        return False
    for direction in (-1, 1):
        supported = covered = continuous = anchored = 0
        for row in rows:
            cols = x[y == row]
            if len(cols) != np.ptp(cols)+1 or len(cols) > 10:
                continue
            outer, inner = sorted((cols.min(), cols.max()), reverse=direction < 0)
            back = outer - direction * np.arange(1, 17)
            front = inner + direction * np.arange(1, 24)
            if min(front.min(), back.min()) < 0 or max(front.max(), back.max()) >= part.shape[1]:
                continue
            base = np.flatnonzero(np.abs(height[row, back]) <= .0045)
            face = np.flatnonzero(part[row, front] & (height[row, front] >= .035))
            if not len(base) or not len(face):
                continue
            trace = np.arange(back[base[0]], front[face[0]]+direction, direction)
            ramp = height[row, trace]
            z = ramp[np.isfinite(ramp)]
            delta = np.diff(z)
            if (len(ramp)-len(z) > 3 or delta.min() < -.0007
                    or np.count_nonzero(delta > .001) < 5 or delta.max() > .028):
                continue
            metal = color[row, cols].astype(float)
            chroma = metal / np.maximum(1., metal.sum(1, keepdims=True))
            if (metal.min() < 150 or np.ptp(metal, axis=0).max() > 65
                    or np.max(np.linalg.norm(chroma-chroma.mean(0), axis=1)) > .035
                    or np.linalg.norm(metal.mean(0)-color[row, trace[-1]]) < 85):
                continue
            if bright_strip:
                # On a clipped metal stripe insist on unbroken colour and
                # depth from the actual floor through the fragment itself.
                strip = np.arange(back[base[0]], inner+direction, direction)
                if (color[row, strip].min() < 195 or not np.isfinite(height[row, strip]).all()
                        or delta.max() > .020 or (delta > .001).sum() < 7):
                    continue
            supported += 1
            covered += len(cols)
            if len(ramp) == len(z) and delta.max() < .010 and (delta > .001).sum() >= 8:
                continuous += 1
                if np.any(np.abs(height[row, back]) <= .003):
                    anchored += 1
        if bright_strip:
            if (supported >= .75 * len(rows) and covered >= .8 * len(x)
                    and continuous >= 3 and anchored >= 3):
                return True
            continue
        if (supported >= .6 * len(rows) and covered >= .6 * len(x)
                and continuous >= max(7, len(rows)/4) and anchored >= 5):
            return True
    return False


def _split_silhouette(y, x, part, height, color):
    """Match a thin vertical stereo smear to the measured plate and coloured face."""
    rows = np.unique(y)
    if len(rows) < 20 or np.ptp(x)>14 or len(y)<45:
        return False
    for direction in (-1, 1):
        accepted = covered = anchored = 0
        for row in rows:
            cols = x[y == row]
            start = cols.min() if direction > 0 else cols.max()
            scan = start + direction*np.arange(-16, 24)
            if scan.min()<0 or scan.max()>=part.shape[1]:
                continue
            z = height[row, scan]
            base = np.flatnonzero(np.abs(z[:16])<=.003)
            faces = np.flatnonzero(part[row,scan] & (z>=.035))
            if len(base)<3 or len(faces)<3 or faces[0]<=16+np.ptp(cols):
                continue
            trace=z[base[-1]:faces[0]+1]
            steps=np.diff(trace[np.isfinite(trace)])
            if (np.isnan(trace).sum()>1 or steps.min()<-.001 or steps.max()>.016
                    or np.count_nonzero(steps>.001)<6):
                continue
            rgb=color[row,scan].astype(float)
            metal=rgb[base[-3:]].mean(0)
            face=np.median(rgb[faces[:6]],axis=0)
            if metal.min()<160 or np.ptp(metal)>60 or np.linalg.norm(metal-face)<95:
                continue
            # No separate colour boundary along the stripe. The last two
            # pixels may be a mix of part and metal at the colour silhouette.
            c=rgb[base[-1]:16+np.ptp(cols)+1]
            diff=np.linalg.norm(c-metal,axis=1)
            direction_rgb=face-metal
            blend=np.clip((c-metal)@direction_rgb/(direction_rgb@direction_rgb),0,1)
            residual=np.linalg.norm(c-metal-blend[:,None]*direction_rgb,axis=1)
            if diff[:-2].max(initial=0)>65 or residual.max()>75:
                continue
            accepted+=1;covered+=len(cols)
            if np.isfinite(trace).all() and steps.max()<.010:anchored+=1
        if accepted>=.50*len(rows) and covered>=.60*len(x) and anchored>=max(6,.25*len(rows)):
            return True
    return False


def _rim_fan(y, x, part, height, color):
    """Check a rim return that tapers to bare metal beside the specimen.

    At a curved backlit edge, stereo can interpolate across the metal up to
    the tall colour boundary. Require both the rising rows and the low rows
    anchored on the same curved edge. Never bridge an independent face.
    """
    rows = np.unique(y)
    if not 18 <= len(rows) <= 36 or np.ptp(x) > 18 or len(x) > 9*len(rows):
        return False
    for direction in (-1, 1):
        rim, rises, base = [], [], []
        covered = 0
        for row in rows:
            cols = x[y == row]
            start = cols.min() if direction > 0 else cols.max()
            scan = start + direction*np.arange(-30, 28)
            if scan.min() < 0 or scan.max() >= part.shape[1]:
                continue
            z = height[row, scan]
            faces = np.flatnonzero(part[row, scan] & (z >= .035))
            last = 30 + np.ptp(cols)
            if len(faces)<4 or faces[0] <= last or faces[0]-last > 12:
                continue
            rgb = color[row, scan].astype(float)
            metal = (rgb.min(1) >= 165) & (np.ptp(rgb, axis=1) <= 60)
            starts = np.flatnonzero(metal[:last+1])
            if not len(starts):
                continue
            edge = starts[0]
            if (edge < 4 or edge > 33 or rgb[edge-4:edge-1].max() > 125
                    or not metal[edge:last+1].all() or part[row, scan[edge:last+1]].any()
                    or np.linalg.norm(rgb[edge:last+1].mean(0)-np.median(rgb[faces[:8]],axis=0)) < 90):
                continue
            trace = z[edge:last+1]
            if not np.isfinite(trace).all() or len(trace)<4:
                continue
            steps = np.diff(trace)
            if steps.min() < -.001 or steps.max() > .006:
                continue
            if np.ptp(trace) >= .006 and trace.max() >= .014 and (steps >= .0004).sum() >= 3:
                rises.append(row)
            elif trace.min() <= .003 and trace.max() <= .010 and steps.max() < .002:
                base.append(row)
            else:
                continue
            rim.append((row, scan[edge]))
            covered += len(cols)
        if len(rises)<6 or len(base)<6 or covered<.62*len(y):
            continue
        r,c = np.asarray(rim).T
        # The low end is on the plate, below the foreshortened rim.
        if (max(rises)<min(base) and abs(c[-1]-c[0])>=12
                and np.max(np.abs(np.diff(c)/np.diff(r)))<=2.5
                and np.all(direction*np.diff(c)<=1)):
            return True
    return False


def _rim_disparity(y, x, part, height, color, *, compact_only=False):
    """Identify a stereo ramp across the curved, backlit rim of the platen.

    Some rows start outside the plate. Follow its visible dark-to-metal
    boundary across rows and require measured floor anchors, a single
    rising depth transition and a distinct, taller foreground behind it.
    """
    rows = np.unique(y)
    if not 10 <= len(rows) <= 36 or np.ptp(x) > 12 or len(y) > 8 * len(rows):
        return False
    for direction in (-1, 1):
        rim = []
        arc = []
        continuous = anchored = covered = 0
        for row in rows:
            cols = x[y == row]
            if len(cols) >= 5 and np.ptp(height[row, cols]) < .002:
                continue
            first = cols.min() if direction > 0 else cols.max()
            scan = first + direction * np.arange(-24, 24)
            if scan.min() < 0 or scan.max() >= color.shape[1]:
                continue
            z = height[row, scan]
            faces = np.flatnonzero(part[row, scan] & (z >= .035))
            if not len(faces) or faces[0] <= 24 + np.ptp(cols):
                continue
            end = faces[0]
            rgb = color[row, scan].astype(float)
            metal = (rgb.min(1) >= 165) & (np.ptp(rgb, axis=1) <= 60)
            starts = np.flatnonzero(metal[:end])
            if not len(starts):
                continue
            edge = starts[0]
            if (edge < 4 or edge > 28 or rgb[edge-4:edge-1].max() > 125
                    or not metal[edge:edge+6].all()
                    or np.linalg.norm(rgb[edge:edge+6].mean(0) - rgb[end]) < 90):
                continue
            # Do not cross a separate colour boundary inside the return.
            last = 24 + np.ptp(cols)
            if last < edge or not metal[edge:last+1].all():
                continue
            # For a short backlit arc, the lower scanlines can lose depth
            # *past* the metal. Require the entire visible arc itself to
            # be measured, taper onto the floor and have one moving rim.
            if 10 <= len(rows) <= 16 and end-last <= 18:
                trace = z[min(edge, 24):last+1]
                dz = np.diff(trace)
                if (len(trace) > 1 and np.isfinite(trace).all()
                        and not part[row, scan[min(edge, 24):last+1]].any()
                        and dz.min() >= -.0008 and dz.max() <= .0055
                        and np.ptp(cols)+1 == len(cols)):
                    arc.append((scan[edge], trace[-1], edge < 24 and abs(z[edge]) <= .003))
            base = np.flatnonzero(np.abs(z[:24]) <= .004)
            begin = base[-1] if len(base) else 24
            v = z[begin:end+1]
            steps = np.diff(v[np.isfinite(v)])
            if (not len(steps) or steps.min() < -.0007 or (steps >= .001).sum() < 5
                    or np.isnan(v).sum() > 3 or steps.max() > .032):
                continue
            rim.append((row, scan[edge]))
            covered += len(cols)
            if np.isfinite(v).all() and steps.max() <= .015 and (steps >= .001).sum() >= 8:
                continuous += 1
                if len(base) and np.any(np.abs(z[edge:24]) <= .004):
                    anchored += 1
        if (len(arc) == len(rows) and np.ptp(rows)+1 == len(rows)
                and continuous >= 6 and anchored >= 2):
            edges, peaks, metal_base = np.asarray(arc).T
            if (np.all(np.isin(direction*np.diff(edges), (-1, -2)))
                    and np.all(metal_base[-4:]) and np.all(np.diff(peaks) <= .0005)
                    and peaks[0] >= .020 and peaks[-1] <= .008
                    and np.min(np.diff(peaks)) >= -.005):
                return True
        if compact_only:
            continue
        if (len(rim) < .7*len(rows) or covered < .7*len(y)
                or continuous < max(6, .4*len(rows)) or anchored < 3):
            continue
        # The projected rim travels across the image, while the stereo
        # smear stays along the silhouette. A vertical stripe fails this.
        r, c = np.asarray(rim).T
        if np.ptp(c) >= 7 and np.max(np.abs(np.diff(c) / np.diff(r))) <= 2.5:
            return True
    return False


def _shared_ramp(body, y, x, part, floor, height, color, *, near_rim=False):
    rows = np.unique(y)
    if len(rows) < 8 or np.ptp(y) > 52 or np.ptp(x) > 28 or not part.any():
        return False
    h = height[y, x]
    # A narrow glint can end at the D405 occlusion gap before it has
    # gained 10 mm. It must still trace back to the plate and the distinct
    # taller foreground on the same rows, with a non-planar depth profile.
    short_edge = np.ptp(h) < .010
    top = np.percentile(height[part], 90)
    if h.min() > .007 or h.max() >= top:
        return False
    rgb = color[y, x]
    clipped = np.mean((rgb.min(1) >= 205) & (rgb.max(1) >= 248))
    centered = body - body.mean(axis=0)
    normal = np.linalg.svd(centered, full_matrices=False)[2][-1]
    residual = np.percentile(np.abs(centered @ normal), 90)
    if (residual >= .0005 and .010 <= np.ptp(h) and h.max() < .85 * top
            and _split_silhouette(y, x, part, height, color)):
        return True
    if np.percentile(h, 95) > .75 * top:
        return False
    if (near_rim and residual >= .0004 and np.ptp(h) >= .014 and h.max() <= .030
            and (_rim_disparity(y, x, part, height, color, compact_only=residual < .0007)
                 or (residual >= .0007 and _rim_fan(y, x, part, height, color)))):
        return True
    if (residual >= .0005 and np.ptp(h) >= .010 and h.max() <= .023
            and clipped >= .70 and rgb.min() >= 195 and np.ptp(x) <= 8
            and _silhouette_ramp(y, x, part, height, color, bright_strip=True)):
        return True
    if (residual >= .001 and np.ptp(h) >= .010
            and _silhouette_ramp(y, x, part, height, color)):
        return True
    # A short, fully saturated patch may span a wide glint on the plate.
    # Require a connected expanse of the same highlight at floor height.
    glint = False
    if short_edge and clipped == 1 and residual >= .0015 and np.ptp(h) >= .006:
        from scipy.ndimage import label
        bright = (color.min(2) >= 205) & (color.max(2) >= 248) & ~part
        labels, _ = label(bright, np.ones((3, 3), bool))
        patch = labels[y[0], x[0]]
        glint = (patch > 0 and (labels[y, x] == patch).all()
                 and np.count_nonzero(floor & (labels == patch)) >= 3 * len(body))
    if not glint and (len(rows) < 12 or (short_edge and (
            np.ptp(h) < .006 or np.ptp(x) > 12 or len(body) > 5 * len(rows)))):
        return False
    if (clipped < .55
            or np.mean((np.ptp(rgb, axis=1) < 54) & (rgb.min(1) > 155)) < .8):
        return False
    # A nearly fully clipped patch uses the same non-planarity and
    # scanline test as the single saturated ramp. Partly exposed pixels
    # require stronger depth evidence.
    saturated = glint or (clipped >= .90 and not short_edge)
    if residual < (.0015 if saturated else .002):
        return False
    # The highlight can fan out horizontally as the face turns. Bind the
    # whole flare to the actual silhouette (including diagonal neighbours),
    # then trace individual rows up to one flare-width back to that face.
    # An isolated white body at the same height must remain in the scene.
    margin = 4
    y0, y1 = max(0, y.min()-margin), y.max()+margin+1
    x0, x1 = max(0, x.min()-margin), x.max()+margin+1
    from scipy.ndimage import distance_transform_edt
    nearby = part[y0:y1, x0:x1]
    if not nearby.any():
        return False
    distance = distance_transform_edt(~nearby)[y-y0, x-x0]
    if np.count_nonzero(distance <= margin) < 3:
        return False
    trace = np.arange(1, max(8, np.ptp(x)+2))
    for direction in (-1, 1):
        matched = covered = 0
        for row in rows:
            cols = x[y == row]
            if not _continuous_highlight(cols, part[row], height[row], color[row]):
                continue
            inner, outer = sorted((cols.min(), cols.max()), reverse=direction < 0)
            foreground = inner - direction * trace
            background = outer + direction * np.arange(21)
            if min(foreground.min(), background.min()) < 0 or max(foreground.max(), background.max()) >= part.shape[1]:
                continue
            near = foreground[part[row, foreground]]
            base = np.flatnonzero(floor[row, background])
            if not len(near) or not len(base) or base[0] < 2:
                continue
            ramp = background[:base[0]+1]
            z = height[row, ramp]
            if (not np.isfinite(z).all() or part[row, ramp].any()
                    or np.diff(z).min() < -.0045 or np.diff(z).max() > .001):
                continue
            # A bright solid with a separate boundary or a foreground at
            # the height of the return is not an occlusion ramp.
            foreground_color = np.median(color[row, near[:5]], axis=0) if glint else color[row, near[0]]
            if (height[row, near[0]] < max(.031, height[row, cols].max() + .006)
                    or np.linalg.norm(foreground_color - color[row, cols].mean(0)) < 85
                    or np.linalg.norm(color[row, outer].astype(float) - color[row, ramp[-1]]) > 75):
                continue
            matched += 1
            covered += len(cols)
        if matched >= (6 if saturated else 9) and covered > .55 * len(body):
            return True
    return False
