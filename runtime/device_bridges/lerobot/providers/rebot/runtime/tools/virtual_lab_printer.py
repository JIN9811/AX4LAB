#!/usr/bin/env python3
"""Measure a synthetic D405 bed burst and prepare a registered STL for virtual planning."""
import argparse
import json
from pathlib import Path

import numpy as np

from grasp_bed_refresh import bed_patch
from grasp_search_surfaces import BED_CENTER_Y, BED_SIZE, BED_ZERO_MM
from printer_specimen import (
    PrinterSpecimenPlacement,
    StlLibrary,
    build_printer_specimen,
    measured_printer_region,
)
from printer_wrist_bed import ARM_JOINTS, camera_candidates, measure_bed
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS


PRINTER = 'printer_right'
SIDE = 'right'
BED_CENTER_WORLD = (.12, -.30, -.005)
BED_HEIGHT_M = .220
REPLAY_TIME = 100.5


def _capture_burst(output, body, camera):
    h, w = 240, 320
    fx, fy, ppx, ppy = 220., 220., w / 2, h / 2
    y, x = np.indices((h, w))
    rays = np.stack(((x - ppx) / fx, (y - ppy) / fy, np.ones_like(x)), axis=-1)
    camera_local = np.linalg.inv(body) @ camera
    local_rays = rays @ camera_local[:3, :3].T
    origin = camera_local[:3, 3]
    color = np.full(rays.shape, 125, dtype=np.uint8)
    folders = []
    for index, height_error in enumerate((-.0002, 0., .0002)):
        with np.errstate(divide='ignore', invalid='ignore'):
            depth = (BED_HEIGHT_M + height_error - origin[2]) / local_rays[..., 2]
            points = local_rays * depth[..., None] + origin
        mask = ((depth >= .07) & (depth <= .5) & (abs(points[..., 0]) < BED_SIZE / 2)
                & (abs(points[..., 1] - BED_CENTER_Y) < BED_SIZE / 2))
        xyz = rays * np.where(mask, depth, 0.)[..., None]
        stamp = 100. + .2 * index
        metadata = dict(side=SIDE, serial=CAMERA_SERIALS[SIDE], frame=f'{SIDE}_camera_color_optical_frame',
                        time=stamp + .04, feedback_time=stamp + .02, frame_received_time=stamp,
                        joints=dict.fromkeys(ARM_JOINTS, 0.), world_camera=camera.tolist(),
                        intrinsics=[fx, fy, ppx, ppy])
        folder = output / f'capture-{index}'
        folder.mkdir(exist_ok=True)
        np.savez_compressed(folder / 'rgbd.npz', xyz=xyz, color=color, mask=mask)
        (folder / 'metadata.json').write_text(json.dumps(metadata))
        folders.append(folder)
    return folders


def _fixture_stl():
    """Generate a closed 18 × 14 × 12 mm cuboid with outward-facing facets."""
    vertices = [(0, 0, 0), (18, 0, 0), (18, 14, 0), (0, 14, 0),
                (0, 0, 12), (18, 0, 12), (18, 14, 12), (0, 14, 12)]
    faces = [((0, 3, 2, 1), (0, 0, -1)), ((4, 5, 6, 7), (0, 0, 1)),
             ((0, 1, 5, 4), (0, -1, 0)), ((2, 3, 7, 6), (0, 1, 0)),
             ((3, 0, 4, 7), (-1, 0, 0)), ((1, 2, 6, 5), (1, 0, 0))]
    lines = ['solid virtual_specimen']
    for (a, b, c, d), normal in faces:
        for triangle in ((a, b, c), (a, c, d)):
            lines.extend(['  facet normal %d %d %d' % normal, '    outer loop'])
            lines.extend('      vertex %d %d %d' % vertices[i] for i in triangle)
            lines.extend(['    endloop', '  endfacet'])
    lines.extend(['endsolid virtual_specimen', ''])
    return '\n'.join(lines).encode('ascii')


def prepare_printer(output):
    """Return measured bed evidence, proposed layout and native specimen candidates."""
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    body = np.eye(4)
    x, y, z = BED_CENTER_WORLD
    body[:3, 3] = [x, y - BED_CENTER_Y, z - BED_HEIGHT_M]
    layout = dict(revision=1, entities=[
        dict(id=PRINTER, world_transform=body.tolist(),
             state={'bed_down_mm': BED_ZERO_MM - BED_HEIGHT_M * 1000. - 10.}),
    ])
    views = camera_candidates(layout, PRINTER)
    captures = _capture_burst(output, body, views[0])
    reading = measure_bed(layout, PRINTER, SIDE, captures, now=REPLAY_TIME, expected_camera=views[0])
    proposed, changes = bed_patch(layout, reading, REPLAY_TIME)
    proposed['revision'] += bool(changes)
    revision = proposed['revision']
    reading['applied_layout_revision'] = revision
    # This replay uses local revision evidence to exercise support validation.
    moveit = dict(state='connected', revision=revision, source_revision=revision, timestamp=REPLAY_TIME)
    region = measured_printer_region(PRINTER, proposed, reading, moveit, now=REPLAY_TIME)
    library = StlLibrary(output / 'stls')
    item = library.add('virtual-specimen.stl', _fixture_stl(), .001)
    specimen = build_printer_specimen(library, region, PrinterSpecimenPlacement(item['id']))
    return dict(bed=reading, views=[camera.tolist() for camera in views], layout=proposed,
                specimen=dict(specimen.as_dict(), mesh_path=str(specimen.mesh_path)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path, help='Directory for replay evidence and printer.json.')
    args = parser.parse_args(argv)
    result = prepare_printer(args.output)
    serialized = json.dumps(result, indent=2, allow_nan=False) + '\n'
    (args.output / 'printer.json').write_text(serialized)
    print(serialized, end='')


if __name__ == '__main__':
    main()
