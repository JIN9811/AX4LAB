"""Replay a D405 JSON/NPZ capture for STL-free printer pickup."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
from scipy.ndimage import binary_closing, binary_dilation, binary_fill_holes, distance_transform_edt, label
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from grasp_search_surfaces import BED_CENTER_Y, BED_SIZE, BED_ZERO_MM, PRINTERS, bed_entities, offset

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/rebot_vr_mock'))
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS, grasp_targets

MIN_TARGET_POINTS = 45


def color_separates(foreground, background, bed_colors):
    """Compare color contrast to this frame's background variation."""
    noise = np.median(np.linalg.norm(bed_colors - background, axis=1))
    return np.linalg.norm(foreground - background) >= max(.05, 2.5 * noise)


def complete_rgb_component(selected, inside, height, valid, rgb, local):
    """Recover lattice depth islands within the selected object's RGB silhouette.

    Metric connectivity alone can keep only the near face of a porous specimen.
    Infer foreground/background colors from this observation, never from CAD or
    simulator truth. Ambiguous color retains the original depth component.
    """
    if rgb is None or np.shape(rgb) != (*selected.shape, 3):
        return selected
    color=np.asarray(rgb,dtype=float)
    if not np.isfinite(color).all() or np.any(color<0):
        return selected
    chroma=color/np.maximum(color.sum(axis=2,keepdims=True),1.)
    bed=binary_dilation(selected,iterations=12)&valid&(np.abs(height)<.006)
    if bed.sum()<MIN_TARGET_POINTS:
        return selected
    foreground=np.median(chroma[selected],axis=0)
    background=np.median(chroma[bed],axis=0)
    contrast=float(np.linalg.norm(foreground-background))
    if not color_separates(foreground, background, chroma[bed]):
        return selected
    silhouette=np.linalg.norm(chroma-foreground,axis=2)<min(.25,.5*contrast)
    blobs,_=label(binary_fill_holes(binary_closing(silhouette,iterations=1)),structure=np.ones((3,3)))
    overlap=np.bincount(blobs[selected]);overlap[0]=0
    if not overlap.any() or overlap.max()<.5*selected.sum():
        return selected
    # Filled RGB holes can see the bed or a flying depth return. New depth
    # islands need foreground color and an interior pixel, not merely a pixel
    # enclosed by the silhouette. Existing lattice/highlight points stay.
    candidate=(blobs==overlap.argmax())&silhouette&inside
    interior=(distance_transform_edt(blobs==overlap.argmax())>2)&candidate
    supported=interior.copy()
    edge=candidate&~interior
    if interior.any() and edge.any():
        # Keep genuine border samples connected to the interior in 3-D;
        # aligned RGB edge pixels with distant depth returns cannot extend it.
        distance,_=cKDTree(local[interior]).query(local[edge])
        supported[edge]=distance<=.003
    completed=selected|supported
    added = completed & ~selected
    if added.any():
        # RGB alignment can paint sparse flying-depth returns with specimen
        # color, including pixels inside a lattice opening. New islands need
        # local 3-D support, not just color. Keep the original depth component
        # intact, and allow dense disconnected lattice faces to join it.
        distance, _ = cKDTree(local[completed]).query(local[completed], k=8)
        radius = np.clip(2 * np.median(distance[:, -1]), .005, .008)
        dense = np.zeros_like(completed)
        dense[completed] = distance[:, -1] <= radius
        completed = selected | (added & dense)
    # Do not grow into a merged room/bed-colored region or a distant return.
    if completed.sum()>3*selected.sum() or np.any(np.ptp(local[completed],axis=0)>.15):
        return selected
    return completed


def refine_rgb_silhouette(selected, height, valid, rgb):
    """Remove connected bed-edge depth tails only when RGB separates object/bed.

    Color is sampled from this depth component and its measured bed surround;
    no specimen hue or dimensions are assumed. Weak contrast keeps depth-only.
    """
    if rgb is None or np.shape(rgb) != (*selected.shape, 3):
        return selected
    yy, xx = np.nonzero(selected)
    if not len(yy):
        return selected
    # Work only around the selected component, not on the full camera frame.
    crop = (slice(max(0, yy.min()-24), min(selected.shape[0], yy.max()+25)),
            slice(max(0, xx.min()-24), min(selected.shape[1], xx.max()+25)))
    mask, z = selected[crop], height[crop]
    color = np.asarray(rgb[crop], dtype=float)
    if not np.isfinite(color).all() or np.any(color < 0):
        return selected
    chroma = color / np.maximum(color.sum(axis=2, keepdims=True), 1.)
    core = mask & (z >= np.median(z[mask])) & (distance_transform_edt(mask) >= 2)
    bed = binary_dilation(mask, iterations=10) & ~mask & valid[crop] & (np.abs(z) < .006)
    if core.sum() < MIN_TARGET_POINTS:
        return selected
    foreground = np.median(chroma[core], axis=0)
    reflected = bed.sum() < MIN_TARGET_POINTS or not color_separates(
        foreground, np.median(chroma[bed], axis=0), chroma[bed])
    if reflected:
        # The near bed can reflect the part, especially on the illuminated
        # side. Retry on a separate ring of measured bed, in the same image.
        # A second ambiguous sample keeps the original depth component.
        distance = distance_transform_edt(~mask)
        bed = (distance > 10) & (distance <= 24) & valid[crop] & (np.abs(z) < .006)
        if bed.sum() < MIN_TARGET_POINTS or not color_separates(
                foreground, np.median(chroma[bed], axis=0), chroma[bed]):
            return selected
    background = np.median(chroma[bed], axis=0)
    # The reflected band must not close an artificial contour around a
    # depth tail when filling holes in a lattice.
    outline = mask if reflected else binary_dilation(mask, iterations=1)
    silhouette = ((np.linalg.norm(chroma-background, axis=2) > np.linalg.norm(chroma-foreground, axis=2))
                  & outline)
    labels, _ = label(silhouette, structure=np.ones((3, 3)))
    overlap = np.bincount(labels[mask]); overlap[0] = 0
    if not overlap.any():
        return selected
    # Fill internal highlights/lattice openings, but retain only valid depth.
    refined = mask & binary_fill_holes(labels == overlap.argmax())
    # Color cannot cut the observed upper specimen surface: a grey edge or
    # highlight at the same depth-supported height is still specimen. Restrict
    # rejection to the band below the observed top. The core minimum can be
    # halfway down a lattice side and used to restore the rejected bed tail.
    shoulder, top = np.quantile(z[core], [.75, .95])
    top_noise = np.clip(2 * (top - shoulder), .0001, .002)
    refined |= mask & (z >= top - top_noise)
    if refined.sum() < max(MIN_TARGET_POINTS, .5*mask.sum()):
        return selected
    result = selected.copy()
    result[crop] = refined
    return result


def transform(value):
    matrix = np.asarray(value, dtype=float)
    if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
            or not np.allclose(matrix[3], [0., 0., 0., 1.])
            or not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), atol=1e-5)
            or not np.isclose(np.linalg.det(matrix[:3, :3]), 1., atol=1e-5)):
        raise ValueError('Expected a rigid transform')
    return matrix


def target_mask(xyz, valid, world_camera, world_bed, *, xy_mm=None, max_height_m=.12, bed_plane=None, rgb=None):
    """Find one depth component, optionally removing RGB-supported bed tails."""
    if (xyz.ndim != 3 or xyz.shape[2] != 3 or valid.shape != xyz.shape[:2] or valid.dtype != np.bool_
            or not .006 < max_height_m <= .26):
        raise ValueError('Expected organised D405 XYZ, a bool depth mask and a valid height envelope')
    world_camera, world_bed = transform(world_camera), transform(world_bed)
    camera_bed = np.linalg.inv(world_bed) @ world_camera
    local = xyz @ camera_bed[:3, :3].T + camera_bed[:3, 3]
    finite = np.isfinite(local).all(axis=2)
    height = local[..., 2]
    if bed_plane is not None:
        plane = np.asarray(bed_plane, dtype=float)
        if plane.shape != (4,) or not np.isfinite(plane).all() or np.linalg.norm(plane[:3]) < .5:
            raise ValueError('Invalid measured bed plane')
        plane /= np.linalg.norm(plane[:3])
        if plane[2] < 0: plane = -plane
        height = local @ plane[:3] + plane[3]
    inside = (valid & finite & (np.abs(local[..., :2]) < BED_SIZE / 2 - .004).all(axis=2)
              & (height > .006) & (height < max_height_m))
    points = local[inside]
    heights = height[inside]
    pixel_index = np.full(inside.shape, -1, dtype=np.int32)
    pixel_index[inside] = np.arange(len(points))
    rows, cols, distances = [], [], []
    # Neighboring pixels can see surfaces on opposite sides of a depth
    # discontinuity. Connect only neighbors that also meet in metric space.
    for first, second in ((pixel_index[1:], pixel_index[:-1]),
                          (pixel_index[:, 1:], pixel_index[:, :-1]),
                          (pixel_index[1:, 1:], pixel_index[:-1, :-1]),
                          (pixel_index[1:, :-1], pixel_index[:-1, 1:])):
        neighbors = (first >= 0) & (second >= 0)
        a, b = first[neighbors], second[neighbors]
        rows.append(a);cols.append(b)
        distances.append(np.linalg.norm(points[a] - points[b], axis=1))
    row, col, distance = np.concatenate(rows), np.concatenate(cols), np.concatenate(distances)
    # At the near D405 view a fixed 8 mm link joins flying edge pixels to
    # the specimen. Scale connectivity to the measured pixel spacing instead.
    spacing = np.median(distance) if len(distance) else .001
    close = distance <= np.clip(1.6 * spacing, .002, .008)
    row, col = row[close], col[close]
    edges = coo_matrix((np.ones(len(row), dtype=bool), (row, col)), shape=(len(points), len(points)))
    _, labels = connected_components(edges.tocsr(), directed=False)
    components = []
    counts = np.bincount(labels)
    for index in np.flatnonzero(counts >= MIN_TARGET_POINTS):
        chunk = points[labels == index]
        low, high = np.quantile(chunk, [.025, .975], axis=0)
        # Enclosure surfaces can be cut by either height or printable XY.
        # A side-wall strip below the height ceiling is still not an isolated
        # object when its connected depth reaches the lateral crop boundary.
        edge_margin = max(.001, 1.5 * spacing)
        clipped_xy = np.any(np.max(np.abs(chunk[:, :2]), axis=0) >= BED_SIZE / 2 - .004 - edge_margin)
        # Test the actual cropped height; quantiles hide sparse top-edge pixels.
        # Thin fragments cannot establish a usable specimen footprint.
        if not clipped_xy and heights[labels == index].max() < max_height_m - .004 and np.all(high[:2] - low[:2] >= .010):
            components.append(index)
    if xy_mm is not None:
        seed = np.asarray(xy_mm, dtype=float) / 1000.
        if seed.shape != (2,) or not np.isfinite(seed).all() or (np.abs(seed) >= BED_SIZE / 2).any():
            raise ValueError('Seed XY must be within the printable bed in millimeters')
        components = [i for i in components if np.min(np.linalg.norm(points[labels == i, :2] - seed, axis=1)) < .012]
    if len(components) > 1:
        ranked = sorted(components, key=lambda i: counts[i], reverse=True)
        # For this single-specimen capture, small disconnected depth patches
        # are not peers of a dominant object. Comparable objects stay ambiguous.
        if counts[ranked[0]] >= 3 * counts[ranked[1]]:
            components = ranked[:1]
    if len(components) != 1:
        raise ValueError(f'Expected one isolated specimen above the bed; found {len(components)}')
    selected = np.zeros_like(inside)
    selected[inside] = labels == components[0]
    selected = refine_rgb_silhouette(selected, height, valid & finite, rgb)
    selected = complete_rgb_component(selected, inside, height, valid & finite, rgb, local)
    return selected, local[selected]


def registered_bed(capture, layout, measurement, printer):
    meta = json.loads((capture / 'metadata.json').read_text())
    side = meta.get('side')
    if (side not in CAMERA_SERIALS or meta.get('serial') != CAMERA_SERIALS[side]
            or meta.get('frame') != side + '_camera_color_optical_frame'):
        raise ValueError('Use a capture from the selected D405 optical frame')
    if measurement is None:
        # Normal pickup uses the registered model. A specimen capture is not
        # a bed calibration and must not silently rewrite the planning scene.
        entity = next(e for e in layout['entities'] if e['id'] == printer)
        down = entity.get('state', {}).get('bed_down_mm')
        if type(down) not in (float, int) or not 0 <= down <= 260:
            raise ValueError('The registered printer model has an invalid bed axis')
        body = transform(bed_entities(layout)[printer])
        world_bed = offset(body, [0., BED_CENTER_Y, (BED_ZERO_MM - down) / 1000.])
        return meta, transform(meta['world_camera']), world_bed
    if (printer not in PRINTERS or measurement.get('schema') != 'rebot.printer_wrist_bed.v1'
            or measurement.get('accepted') is not True
            or measurement.get('applied_layout_revision', measurement.get('layout_revision')) != layout.get('revision')
            or measurement.get('applied_bed_revision', measurement.get('bed_revision',0)) != layout.get('bed_revision',0)
            or measurement.get('surface') != printer or measurement.get('side', side) != side):
        raise ValueError('D405 bed measurement and layout revision must match the selected printer')
    capture_time, measured_time = meta.get('time'), measurement.get('timestamp')
    down = measurement.get('bed_down_mm')
    if (type(capture_time) not in (float, int) or type(measured_time) not in (float, int)
            or not 0 <= capture_time - measured_time <= 120
            or type(down) not in (float, int) or not 0 <= down <= 260):
        raise ValueError('Use a capture made after bed measurement within the same observation session')
    world_camera = transform(meta['world_camera'])
    body = transform(bed_entities(layout)[printer])
    if not np.allclose(transform(measurement.get('printer_world_transform')), body, atol=1e-5, rtol=0):
        raise ValueError('The measured printer body transform differs from the layout')
    world_bed = offset(body, [0., BED_CENTER_Y, (BED_ZERO_MM - down) / 1000.])
    return meta, world_camera, world_bed


def observation_support_alignment(xyz, valid, world_camera, world_bed):
    """Put a biased wrist exposure on the same support basis as a good one.

    Reuse the table fitter on this exposure only. No additional bed capture,
    model update or prerequisite: insufficient support leaves the existing
    camera transform alone. Small residuals preserve successful input exactly.
    """
    from rebot_vr_mock.table_registration import fit_table_alignment
    bed_camera = np.linalg.inv(world_bed) @ world_camera
    local = xyz @ bed_camera[:3, :3].T + bed_camera[:3, 3]
    support = (valid & np.isfinite(local).all(axis=2)
               & (np.abs(local[..., :2]) < BED_SIZE / 2 - .010).all(axis=2)
               & (np.abs(local[..., 2]) < .035))
    try:
        points = local[support]
        correction, report = fit_table_alignment(points, [0., 0.], height_tolerance=.035)
    except ValueError:
        return None
    # A tilted bed can cross zero at its center. Check the fitted surface
    # over the visible inliers only, without another exposure or plane fit.
    if abs(report['height_at_anchor_m']) <= .006:
        normal = np.asarray(report['plane_normal'])
        sample = points[::max(1, (len(points) + 4999) // 5000)]
        residual = sample @ normal + report['plane_offset_m']
        inliers = np.abs(residual) <= .002
        if not inliers.any():
            return None
        heights = sample[inliers, 2] - residual[inliers] / normal[2]
        edge = float(np.quantile(np.abs(heights), .95))
        # A visible edge above the segmentation floor joins the plate to
        # the specimen. A low edge alone does not, unless the tilt itself is
        # significant. Measure both on the same exposure.
        tilt = float(np.quantile(np.abs(heights - report['height_at_anchor_m']), .95))
        if max(float(np.quantile(heights, .95)), tilt) <= .006:
            return None
        report['visible_height_p95_m'] = edge
    report['frame'] = 'printer_bed'
    return world_bed @ correction @ np.linalg.inv(world_bed), report


def register_observation(capture, layout, measurement, printer):
    """One observation frame shared by depth, YOLO, FoundationPose and display."""
    meta, world_camera, world_bed = registered_bed(capture, layout, measurement, printer)
    planes = [sample['plane'] for sample in (measurement or {}).get('observations', ()) if 'plane' in sample]
    bed_plane = None
    if planes:
        coefficients = np.array([[*p['normal'], p['d']] for p in planes], dtype=float)
        coefficients /= np.linalg.norm(coefficients[:, :3], axis=1)[:, None]
        coefficients[coefficients[:, 2] < 0] *= -1
        bed_plane = np.median(coefficients, axis=0)
        body_from_bed = [0., BED_CENTER_Y, (BED_ZERO_MM - measurement['bed_down_mm']) / 1000.]
        bed_plane[3] += bed_plane[:3] @ body_from_bed
    registration = None
    nominal = world_camera
    if bed_plane is not None:
        # Apply the table's same rigid correction to segmentation and every TCP;
        # anchoring an uncorrected cloud to the mean bed Z inflates its height.
        from rebot_vr_mock.table_registration import plane_alignment, SURFACE_METHOD
        normal = world_bed[:3,:3] @ bed_plane[:3]
        plane_offset = float(bed_plane[3] - normal @ world_bed[:3,3])
        correction = plane_alignment(normal, plane_offset, world_bed[:2,3], support_z=world_bed[2,3])
        registration = dict(method=SURFACE_METHOD, surface=printer,
            plane_normal=normal.tolist(), plane_offset_m=plane_offset,
            support_z_m=float(world_bed[2,3]), anchor_xy=world_bed[:2,3].tolist(),
            world_correction=correction.tolist(), source='measured_d405_bed_plane',
            observed_dof=['height','roll','pitch'], unobserved_dof=['x','y','yaw'])
        world_camera = correction @ nominal

    # Fixed-mouth XY/yaw registration does not need a bed-height measurement.
    # Use the same exposure and saved bed Z; no camera move or layout mutation.
    from printer_entrance_registration import register_entrance
    body = transform(bed_entities(layout)[printer])
    with np.load(capture / 'rgbd.npz', allow_pickle=False) as data:
        xyz, valid = data['xyz'], data['mask']
        entrance_correction, entrance = register_entrance(
            xyz, valid, world_camera, body,
            float((np.linalg.inv(body) @ world_bed)[2, 3]))
    from printer_contact_frame import complete_entrance
    entrance = complete_entrance(Path(__file__).resolve().parents[1], layout, printer, meta, entrance)
    if entrance.get('retained_dof'):
        entrance_correction = np.asarray(entrance['world_correction'])
    if registration is not None:
        registration['entrance'] = entrance
        if entrance['accepted']:
            registration.update(method='printer_bed_entrance_rigid_v1',
                source='measured_d405_bed_and_fixed_entrance',
                bed_world_correction=correction.tolist(),
                world_correction=(entrance_correction @ correction).tolist(),
                observed_dof=['height', 'roll', 'pitch', *entrance['observed_dof']],
                unobserved_dof=[d for d in ('x', 'y', 'yaw') if d not in entrance['observed_dof']])
            world_camera = entrance_correction @ world_camera
    elif entrance['accepted']:
        registration = dict(method='printer_entrance_rigid_v1', surface=printer,
            source='d405_fixed_entrance_saved_bed', entrance=entrance,
            world_correction=entrance_correction.tolist(),
            observed_dof=entrance['observed_dof'],
            unobserved_dof=['height', 'roll', 'pitch', *entrance['unobserved_dof']])
        world_camera = entrance_correction @ world_camera
    if bed_plane is None:
        support = observation_support_alignment(xyz, valid, world_camera, world_bed)
        if support is not None:
            support_correction, support_report = support
            previous = (registration or {}).get('world_correction', np.eye(4))
            observed = ['height', 'roll', 'pitch', *(registration or {}).get('observed_dof', [])]
            registration = {**(registration or {}), 'method': 'printer_observation_rigid_v1',
                'surface': printer, 'source': 'same_d405_exposure', 'entrance': entrance,
                'observation_support': support_report,
                'world_correction': (support_correction @ previous).tolist(),
                'observed_dof': observed,
                'unobserved_dof': [d for d in ('x', 'y', 'yaw') if d not in observed]}
            world_camera = support_correction @ world_camera
    meta = {**meta, 'entrance_registration': entrance}
    if registration is not None:
        meta = {**meta, 'nominal_world_camera':nominal.tolist(), 'world_camera':world_camera.tolist(),
                'table_registration':registration, 'calibrated':False}
    (capture/'registered-metadata.json').write_text(json.dumps(meta, indent=2, allow_nan=False)+'\n')
    return meta, world_camera, world_bed


def prepare(capture, layout, measurement, printer, *, xy_mm=None):
    meta, world_camera, world_bed = register_observation(capture, layout, measurement, printer)
    with np.load(capture / 'rgbd.npz', allow_pickle=False) as data:
        mask, target = target_mask(data['xyz'], data['mask'], world_camera, world_bed,
                                  xy_mm=xy_mm, rgb=data['color'] if 'color' in data.files else None)
    registration = meta.get('table_registration')
    result = dict(schema='rebot.printer_graspnet.v1', printer=printer, side=meta['side'], layout_revision=layout['revision'],
                  bed_revision=layout.get('bed_revision',0),
                  timestamp=meta['time'], depth_points=int(mask.sum()), center_bed_m=np.median(target, axis=0).tolist(),
                  world_from_bed=world_bed.tolist(), extrinsics_source=meta.get('extrinsics_source'),
                  camera_calibrated=meta.get('calibrated') is True, candidates=[])
    if registration is not None:
        result['table_registration'] = registration
        result['camera_calibrated'] = False
    return mask, world_camera, result


def replay(capture, layout, measurement, printer, output, *, runtime=None, xy_mm=None):
    mask, camera, result = prepare(capture, layout, measurement, printer, xy_mm=xy_mm)
    output.mkdir(parents=True, exist_ok=False)
    np.save(output / 'target-mask.npy', mask)
    if runtime is not None:
        for name in ('rgbd.npz', 'metadata.json'):
            shutil.copyfile(capture / name, output / name)
        subprocess.run([str(runtime / 'venv/bin/python'), str(Path(__file__).with_name('graspnet_infer.py')),
                        '--runtime', str(runtime), '--capture', str(output),
                        '--target-mask', str(output / 'target-mask.npy')], timeout=120, check=True)
        for index, grasp in enumerate(np.load(output / 'grasps.npy', allow_pickle=False)):
            try:
                tcp, pregrasp = grasp_targets(grasp, camera, .08)
            except ValueError:
                continue
            result['candidates'].append(dict(index=index, score=float(grasp[0]), width_m=float(grasp[1]),
                                             world_from_tcp=tcp.tolist(), world_from_pregrasp=pregrasp.tolist()))
        result['inference'] = json.loads((output / 'result.json').read_text())
    (output / 'printer-pick.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--layout', type=Path, required=True)
    parser.add_argument('--measurement', type=Path, required=True)
    parser.add_argument('--printer', choices=PRINTERS, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--graspnet-runtime', type=Path, help='Run local inference after extracting the D405 mask')
    parser.add_argument('--xy-mm', type=float, nargs=2, metavar=('X', 'Y'), help='Select the specimen near this bed XY')
    args = parser.parse_args()
    result = replay(args.capture, json.loads(args.layout.read_text()), json.loads(args.measurement.read_text()),
                    args.printer, args.output, runtime=args.graspnet_runtime, xy_mm=args.xy_mm)
    print(json.dumps({'target_points': result['depth_points'], 'candidates': len(result['candidates'])}))


if __name__ == '__main__':
    main()
