import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from printer_specimen import (PrinterSpecimenPlacement, StlLibrary, build_printer_specimen,
                              main, measured_printer_region, placement_from_ax4lab)
from grasp_search_surfaces import BED_CENTER_Y


def make_mesh(x=30, y=20, z=15):
    vertices = [(10, -5, 4), (10+x, -5, 4), (10, -5+y, 4), (10, -5, 4+z)]
    triangles = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
    facets = ['facet normal 0 0 0\nouter loop\n' + '\n'.join(
        'vertex %s %s %s' % vertices[i] for i in triangle
    ) + '\nendloop\nendfacet' for triangle in triangles]
    return ('solid model\n' + '\n'.join(facets) + '\nendsolid model\n').encode()


@pytest.fixture
def library(tmp_path):
    stls = StlLibrary(tmp_path/'library')
    return stls, stls.add('part.stl', make_mesh(), .001)['id']


@pytest.fixture
def evidence():
    pose = [[0., -1., 0., .8], [1., 0., 0., -.3], [0., 0., 1., .2], [0., 0., 0., 1.]]
    layout = {'revision': 7, 'entities': [
        {'id': 'printer_left', 'world_transform': np.eye(4).tolist(), 'state': {'bed_down_mm': 5.}},
        {'id': 'printer_right', 'world_transform': pose, 'state': {'bed_down_mm': 100.}},
    ]}
    measurement = dict(schema='rebot.printer_wrist_bed.v1', surface='printer_right', accepted=True,
                       timestamp=99., layout_revision=7, bed_down_mm=101.,
                       observed_bed_down_mm={'printer_right': 101.}, printer_world_transform=pose)
    moveit = dict(state='connected', revision=7, source_revision=7, timestamp=99.5)
    return layout, measurement, moveit


def test_rotated_noncentered_mesh_sits_on_observed_right_bed(library, evidence):
    stls, ident = library
    region = measured_printer_region('printer_right', *evidence, now=100.)
    assert [region.x, region.y, region.z] == pytest.approx([.8-BED_CENTER_Y, -.3, .4412])
    placement = PrinterSpecimenPlacement(ident, x_mm=18., y_mm=-12., yaw_deg=90.)
    specimen = build_printer_specimen(stls, region, placement, {'left_joint1': .2})
    box = np.array(specimen.geometry['box_world'])
    corners = np.array(specimen.geometry['corners_world'])
    assert box[:3, 3] == pytest.approx([.812-BED_CENTER_Y, -.282, .448701])
    assert box[:2, :2] == pytest.approx(-np.eye(2))
    assert min(corners[:, 2]) == pytest.approx(region.z + 1e-6)
    assert specimen.geometry['dimensions_m'] == pytest.approx([.030, .020, .015])
    assert specimen.candidates
    for grasp, target, pre, joints in specimen.candidates:
        assert grasp.shape == (17,) and grasp[3] == 0.
        assert joints == {'left_joint1': .2}
        assert target[2, 3] > region.z
        assert pre[:3, 3] - target[:3, 3] == pytest.approx(-.08 * target[:3, 0])


def test_registered_asset_and_printable_boundary(library, evidence):
    stls, ident = library
    region = measured_printer_region('printer_right', *evidence, now=100.)
    specimen = build_printer_specimen(stls, region, PrinterSpecimenPlacement(ident))
    assert specimen.as_dict()['bed_xy_mm'] == [0., 0.]
    assert specimen.as_dict()['bed_yaw_deg'] == 0.
    with pytest.raises(ValueError, match='printable area'):
        build_printer_specimen(stls, region, PrinterSpecimenPlacement(ident, x_mm=120.))
    with pytest.raises(ValueError, match='Invalid STL ID'):
        PrinterSpecimenPlacement('../unregistered.stl')
    path = stls.mesh_path(ident)
    path.chmod(0o644)
    path.write_bytes(make_mesh(x=31))
    with pytest.raises(ValueError, match='hash'):
        build_printer_specimen(stls, region, PrinterSpecimenPlacement(ident))


def test_placement_centers_the_rotated_mesh_footprint(library, evidence):
    stls, ident = library
    region = measured_printer_region('printer_right', *evidence, now=100.)
    specimen = build_printer_specimen(stls, region, PrinterSpecimenPlacement(ident, yaw_deg=25.))
    world = np.array(specimen.geometry['object_world'])
    vertices = np.array([[10, -5, 4], [40, -5, 4], [10, 15, 4], [10, -5, 19]]) * .001
    xy_world = (vertices @ world[:3, :3].T + world[:3, 3])[:, :2]
    xy_bed = (xy_world - [region.x, region.y]) @ region.rotation()
    assert (xy_bed.min(axis=0) + xy_bed.max(axis=0)) / 2. == pytest.approx([0., 0.])


def test_model_can_be_spawned_when_jaws_cannot_enclose_it(library, evidence):
    stls, _ = library
    ident = stls.add('wide.stl', make_mesh(x=105, y=90), .001)['id']
    region = measured_printer_region('printer_right', *evidence, now=100.)
    specimen = build_printer_specimen(stls, region, PrinterSpecimenPlacement(ident))
    assert specimen.candidates == ()


@pytest.mark.parametrize(('location', 'patch', 'error'), [
    (1, {'timestamp': 90.}, 'D405'),
    (1, {'timestamp': 101.}, 'D405'),
    (1, {'surface': 'printer_left'}, 'D405'),
    (1, {'accepted': False}, 'D405'),
    (1, {'layout_revision': 6}, 'revision'),
    (2, {'source_revision': 8}, 'MoveIt'),
    (2, {'timestamp': 90.}, 'MoveIt'),
    (2, {'state': 'error'}, 'MoveIt'),
])
def test_rejects_stale_or_other_printer_evidence(evidence, location, patch, error):
    evidence[location].update(patch)
    with pytest.raises(RuntimeError, match=error):
        measured_printer_region('printer_right', *evidence, now=100.)


def test_applied_revision_preserves_frame_and_measured_height(evidence):
    layout, measurement, moveit = evidence
    measurement.update(layout_revision=6, applied_layout_revision=7)
    measured_printer_region('printer_right', *evidence, now=100.)
    layout['entities'][1]['world_transform'] = np.eye(4).tolist()
    with pytest.raises(RuntimeError, match='frame changed'):
        measured_printer_region('printer_right', *evidence, now=100.)
    layout['entities'][1]['world_transform'] = measurement['printer_world_transform']
    layout['entities'][1]['state']['bed_down_mm'] = 120.
    with pytest.raises(RuntimeError, match='height differs'):
        measured_printer_region('printer_right', *evidence, now=100.)


def test_left_bed_uses_its_own_position_and_height(evidence):
    layout, measurement, moveit = evidence
    measurement.update(surface='printer_left', bed_down_mm=5., observed_bed_down_mm={'printer_left': 5.},
                       printer_world_transform=np.eye(4).tolist())
    region = measured_printer_region('printer_left', layout, measurement, moveit, now=100.)
    assert (region.x, region.y, region.z, region.yaw) == pytest.approx((0., BED_CENTER_Y, .3372, 0.))


def test_ax4lab_job_uses_actual_plate_center_and_explicit_yaw(library):
    _, ident = library
    bounds = dict(source='extrusion_moves', center_x_mm=148., center_y_mm=118.)
    placement = placement_from_ax4lab(ident, 'print-55', bounds, yaw_deg=30., plate_to_bed_yaw_deg=90.)
    assert (placement.x_mm, placement.y_mm, placement.yaw_deg) == pytest.approx((10., 20., 120.))
    assert placement.print_job_id == 'print-55'
    with pytest.raises(ValueError, match='extrusion'):
        placement_from_ax4lab(ident, 'print-55', {**bounds, 'source': 'size_only'},
                              yaw_deg=30., plate_to_bed_yaw_deg=0.)


def test_standalone_replay_emits_model_and_candidates(library, evidence, tmp_path, capsys):
    stls, ident = library
    names = ['layout', 'measurement', 'moveit-status']
    argv = ['--library', str(stls.directory), '--printer', 'printer_right', '--stl-id', ident,
            '--as-of', '100']
    for name, data in zip(names, evidence, strict=True):
        file = tmp_path / (name + '.json')
        file.write_text(json.dumps(data))
        argv.extend(['--' + name, str(file)])
    main(argv)
    report = json.loads(capsys.readouterr().out)
    assert report['surface'] == 'printer_right' and report['layout_revision'] == 7
    assert report['stl_id'] == ident and report['bed_xy_mm'] == [0., 0.]
    assert report['candidates'][0]['target'][2][3] > .4412


def test_offline_ros_artifacts_preserve_collision_matrix(library, evidence):
    pytest.importorskip('moveit_msgs')
    from moveit_msgs.msg import AllowedCollisionEntry, PlanningScene
    from visualization_msgs.msg import Marker

    stls, ident = library
    region = measured_printer_region('printer_right', *evidence, now=100.)
    specimen = build_printer_specimen(stls, region, PrinterSpecimenPlacement(ident))
    marker = specimen.marker()
    assert marker.type == Marker.MESH_RESOURCE and marker.mesh_resource == stls.mesh_path(ident).as_uri()
    assert (marker.scale.x, marker.scale.y, marker.scale.z) == (.001, .001, .001)
    assert marker.pose.position.z == pytest.approx(region.z - .004 + 1e-6)
    scene = PlanningScene()
    scene.allowed_collision_matrix.entry_names = ['table_top']
    scene.allowed_collision_matrix.entry_values = [AllowedCollisionEntry(enabled=[True])]
    diff = specimen.planning_scene(scene, side='right')
    assert diff.is_diff and diff.robot_state.is_diff
    obj, = diff.world.collision_objects
    assert obj.id == 'grasp_search_specimen' and obj.header.frame_id == 'world'
    assert obj.primitive_poses[0].position.z == pytest.approx(region.z + .0075 + 1e-6)
    assert scene.allowed_collision_matrix.entry_names == ['table_top']
    acm = diff.allowed_collision_matrix
    row = acm.entry_values[acm.entry_names.index(obj.id)].enabled
    assert acm.entry_values[0].enabled[0]
    assert row[acm.entry_names.index('right_gripper_left')]
    assert not row[acm.entry_names.index('left_gripper_left')]
