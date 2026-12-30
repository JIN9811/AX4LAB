import json
from pathlib import Path

import numpy as np
import pytest

from grasp_search_surfaces import BED_CENTER_Y, BED_ZERO_MM, offset
from printer_graspnet import prepare, replay, target_mask
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS


@pytest.mark.parametrize('name', ['left_bed_bias_a', 'left_bed_bias_b', 'right_success_20261209'])
def test_recorded_pickup_uses_one_support_basis_without_an_extra_capture(tmp_path, name):
    from copy import deepcopy
    fixtures = Path(__file__).parent / 'fixtures/printer_rgbd'
    fixture = json.loads((fixtures / (name + '.json')).read_text())
    layout = deepcopy(fixture['layout'])
    meta = fixture['metadata']
    (tmp_path / 'metadata.json').write_text(json.dumps(meta))
    with np.load(fixtures / (name + '.npz')) as data:
        np.savez(tmp_path / 'rgbd.npz', xyz=data['xyz'], mask=data['mask'], color=data['color'])
        mask, camera, result = prepare(tmp_path, layout, None, 'printer_' + meta['side'])
        if meta['side'] == 'right':
            # Preserve the successful right-arm input, mask and grasp frame.
            np.testing.assert_array_equal(mask, data['original_target'])
            np.testing.assert_array_equal(camera, data['original_camera'])
        else:
            assert mask.sum() > 2000
            ys, xs = np.nonzero(mask)
            assert 280 < np.median(xs) < 325 and 250 < np.median(ys) < 300
            bed = np.asarray(result['world_from_bed'])
            local_camera = np.linalg.inv(bed) @ camera
            local = data['xyz'][mask] @ local_camera[:3, :3].T + local_camera[:3, 3]
            assert .035 < np.median(local[:, 2]) < .045
            assert np.quantile(local[:, 2], .98) < .055
            registration = result['table_registration']['observation_support']
            assert .014 < registration['height_at_anchor_m'] < .020
    # This is a correction of the existing exposure, not a model/bed update.
    assert layout == fixture['layout']
    assert json.loads((tmp_path / 'metadata.json').read_text()) == meta
    np.testing.assert_allclose(prepare(tmp_path, layout, None, 'printer_' + meta['side'])[1], camera)


@pytest.mark.parametrize('side', ['left', 'right'])
def test_pickup_uses_saved_bed_without_a_measurement(tmp_path, side):
    from copy import deepcopy
    xyz, valid = organised_points()
    body = np.eye(4)
    body[:3, 3] = [.8, .3 if side == 'left' else -.3, .2]
    bed = offset(body, [0., BED_CENTER_Y, (BED_ZERO_MM - 260.) / 1000.])
    np.savez(tmp_path / 'rgbd.npz', xyz=xyz, mask=valid)
    meta = dict(side=side, serial=CAMERA_SERIALS[side], frame=side+'_camera_color_optical_frame',
                time=105., world_camera=bed.tolist())
    (tmp_path / 'metadata.json').write_text(json.dumps(meta))
    layout = dict(revision=4, bed_revision=7, entities=[dict(id='printer_'+side,
        world_transform=body.tolist(), state={'bed_down_mm':260.})])
    before = deepcopy(layout)
    mask, camera, result = prepare(tmp_path, layout, None, 'printer_'+side)
    assert mask.sum() == 72
    np.testing.assert_allclose(camera, bed)
    assert layout == before
    assert result.get('table_registration') is None


def test_color_completion_does_not_add_sparse_flying_depth_inside_silhouette():
    from rebot_vr_mock.specimen_collision import fit_specimen_box
    fixtures = Path(__file__).parent/'fixtures/printer_rgbd'
    fixture = json.loads((fixtures/'right_nominal_center.json').read_text())
    camera = np.asarray(fixture['metadata']['world_camera'])
    body = np.asarray(next(e for e in fixture['layout']['entities'] if e['id']=='printer_right')['world_transform'])
    bed = offset(body, [0., BED_CENTER_Y, (BED_ZERO_MM-260.)/1000.])
    with np.load(fixtures/'right_nominal_center.npz') as data:
        mask, _ = target_mask(data['xyz'], data['mask'], camera, bed, rgb=data['color'])
        points = data['xyz'][mask] @ camera[:3,:3].T + camera[:3,3]
        _, extent = fit_specimen_box(points)
        # Nine sparse RGB-completion returns formerly stretched it to 79 mm.
        assert max(extent[:2]) < .065
        assert mask.sum() >= .95 * data['original_target'].sum()


def test_center_specimen_uses_entrance_alignment_when_bed_measurement_is_disabled(tmp_path):
    from copy import deepcopy
    from rebot_vr_mock.specimen_collision import fit_specimen_box
    fixtures = Path(__file__).parent/'fixtures/printer_rgbd'
    fixture = json.loads((fixtures/'right_nominal_center.json').read_text())
    layout = deepcopy(fixture['layout'])
    (tmp_path/'metadata.json').write_text(json.dumps(fixture['metadata']))
    with np.load(fixtures/'right_nominal_center.npz') as data:
        np.savez(tmp_path/'rgbd.npz', xyz=data['xyz'], mask=data['mask'], color=data['color'])
        mask, camera, result = prepare(tmp_path, layout, None, 'printer_right')
        points = data['xyz'][mask] @ camera[:3,:3].T + camera[:3,3]
    box, _ = fit_specimen_box(points)
    local = np.linalg.inv(result['world_from_bed']) @ box
    assert abs(local[0,3]) < .015  # Left/right center, formerly -44 mm.
    registration = result['table_registration']
    assert registration['observed_dof'] == ['x', 'y', 'yaw']
    correction = np.asarray(registration['world_correction'])
    np.testing.assert_array_equal(correction[2], [0., 0., 1., 0.])
    np.testing.assert_allclose(camera, correction @ np.asarray(fixture['metadata']['world_camera']))
    np.testing.assert_allclose(prepare(tmp_path, layout, None, 'printer_right')[1], camera)
    assert layout == fixture['layout']
    assert json.loads((tmp_path/'metadata.json').read_text()) == fixture['metadata']


@pytest.mark.parametrize('name', ['bed_edge_tail', 'successful_depth_fallback'])
def test_saved_rgbd_refines_bed_tail_without_changing_successful_depth_mask(tmp_path, name):
    from rebot_vr_mock.specimen_collision import fit_specimen_box
    fixtures = Path(__file__).parent / 'fixtures/printer_rgbd'
    fixture = json.loads((fixtures / (name + '.json')).read_text())
    data = np.load(fixtures / (name + '.npz'))
    np.savez(tmp_path / 'rgbd.npz', xyz=data['xyz'], color=data['color'], mask=data['mask'])
    (tmp_path / 'metadata.json').write_text(json.dumps(fixture['metadata']))
    mask, camera, _ = prepare(tmp_path, fixture['layout'], fixture['measurement'], 'printer_left')
    original = data['original_target']
    if name == 'successful_depth_fallback':
        # Compare identical input with/without RGB so the existing depth
        # implementation remains the fallback, without a second segmentation.
        np.savez(tmp_path / 'rgbd.npz', xyz=data['xyz'], mask=data['mask'])
        depth_only, _, _ = prepare(tmp_path, fixture['layout'], fixture['measurement'], 'printer_left')
        np.testing.assert_array_equal(mask, depth_only)
    else:
        assert mask.sum() >= .8 * original.sum()
        assert not np.any(mask & ~original)
        world = data['xyz'][mask] @ camera[:3, :3].T + camera[:3, 3]
        _, dimensions = fit_specimen_box(world)
        # The recorded failure contained an extra 45 mm strip of grey bed.
        assert max(dimensions[:2]) < .065


@pytest.mark.parametrize('color', [(210, 55, 25), (25, 210, 55), (55, 25, 210)])
def test_rgb_refinement_uses_observed_color_not_a_fixed_hue(color):
    yy, xx = np.mgrid[:90, :120]
    xyz = np.dstack(((xx - 60) * .001, (yy - 45) * .001, np.zeros_like(xx))).astype(float)
    # A continuous depth edge joins a grey background strip to the specimen.
    xyz[30:65, 50:85, 2] = .05
    xyz[38:57, 15:50, 2] = np.linspace(.007, .049, 35)
    rgb = np.full(xyz.shape, 120, dtype=np.uint8)
    rgb[30:65, 50:85] = color
    rgb[40:45, 65:70] = 220  # White internal highlights retain valid depth.
    valid = np.ones(xx.shape, dtype=bool)
    mask, _ = target_mask(xyz, valid, np.eye(4), np.eye(4), rgb=rgb)
    assert not mask[:, :50].any()
    assert mask[30:65, 50:85].all()
    # Neutral/bed-colored specimens retain the depth-only result.
    depth_only, _ = target_mask(xyz, valid, np.eye(4), np.eye(4))
    neutral, _ = target_mask(xyz, valid, np.eye(4), np.eye(4), rgb=np.full_like(rgb, 120))
    np.testing.assert_array_equal(neutral, depth_only)


def test_bed_colored_edge_on_same_specimen_surface_keeps_its_depth():
    yy, xx = np.mgrid[:90, :120]
    xyz = np.dstack(((xx - 60) * .001, (yy - 45) * .001, np.zeros_like(xx))).astype(float)
    xyz[30:65, 50:85, 2] = .05
    rgb = np.full(xyz.shape, 120, dtype=np.uint8)
    rgb[30:65, 50:80] = (210, 55, 25)
    valid = np.ones(xx.shape, dtype=bool)
    depth, _ = target_mask(xyz, valid, np.eye(4), np.eye(4))
    color, _ = target_mask(xyz, valid, np.eye(4), np.eye(4), rgb=rgb)
    # The last five grey columns are real specimen, not a bed depth tail.
    np.testing.assert_array_equal(color, depth)


def organised_points():
    y, x = np.mgrid[:40, :50]
    xyz = np.dstack(((x - 25) * .006, (y - 20) * .006, np.zeros_like(x))).astype(float)
    xyz[15:24, 21:29, 2] = .045
    xyz[:, :3, 2] = .09  # Outside the printable area.
    return xyz, np.ones(x.shape, dtype=bool)


def test_depth_only_mask_excludes_bed_and_enclosure_and_rejects_ambiguity():
    xyz, valid = organised_points()
    frame = np.eye(4)
    mask, selected = target_mask(xyz, valid, frame, frame)
    assert mask.sum() == 72
    assert np.allclose(selected[:, 2], .045)
    xyz[6:13, 11:18, 2] = .03
    with pytest.raises(ValueError, match='found 2'):
        target_mask(xyz, valid, frame, frame)
    seeded, _ = target_mask(xyz, valid, frame, frame, xy_mm=(0., 0.))
    assert np.array_equal(mask, seeded)


def test_saved_capture_uses_d405_frame_and_confirmed_revision(tmp_path):
    capture = tmp_path / 'd405'
    capture.mkdir()
    xyz, valid = organised_points()
    body = np.eye(4)
    body[:3, 3] = [1., 1., .748]
    bed = offset(body, [0., BED_CENTER_Y, (BED_ZERO_MM - 110.) / 1000.])
    np.savez(capture / 'rgbd.npz', xyz=xyz, mask=valid)
    meta = dict(side='right', serial=CAMERA_SERIALS['right'], frame='right_camera_color_optical_frame',
                time=105., world_camera=bed.tolist(), extrinsics_source='replay fixture')
    (capture / 'metadata.json').write_text(json.dumps(meta))
    layout = dict(revision=4, entities=[dict(id='printer_right', world_transform=body.tolist())])
    measurement = dict(schema='rebot.printer_wrist_bed.v1', surface='printer_right', accepted=True,
                       layout_revision=4, timestamp=104., bed_down_mm=110.,
                       printer_world_transform=body.tolist())
    output = tmp_path / 'result'
    result = replay(capture, layout, measurement, 'printer_right', output)
    assert result['depth_points'] == 72
    assert np.allclose(result['world_from_bed'], bed)
    assert np.load(output / 'target-mask.npy').sum() == 72
    assert 'candidates' in json.loads((output / 'printer-pick.json').read_text())
    with pytest.raises(ValueError, match='revision'):
        prepare(capture, layout, {**measurement, 'layout_revision': 3}, 'printer_right')
    with pytest.raises(ValueError, match='after bed measurement'):
        prepare(capture, layout, {**measurement, 'timestamp': 106.}, 'printer_right')
    with pytest.raises(ValueError, match='transform differs'):
        prepare(capture, layout, {**measurement, 'printer_world_transform': np.eye(4).tolist()}, 'printer_right')
    (capture / 'metadata.json').write_text(json.dumps({**meta, 'serial': 'D555'}))
    with pytest.raises(ValueError, match='D405'):
        prepare(capture, layout, measurement, 'printer_right')


def test_measured_tilted_bed_is_not_part_of_specimen():
    xyz, valid = organised_points()
    # Tilt gives one end of the empty bed more than 6 mm world-Z rise.
    xyz[..., 2] += .08 * xyz[..., 0]
    normal = np.array([-.08, 0., 1.]); normal /= np.linalg.norm(normal)
    mask, _ = target_mask(xyz, valid, np.eye(4), np.eye(4), bed_plane=[*normal, 0.])
    assert mask.sum() == 72


@pytest.mark.parametrize('side', ['left', 'right'])
def test_measured_bed_levels_cloud_and_grasp_in_same_frame(tmp_path, side):
    from scipy.spatial.transform import Rotation
    from rebot_vr_mock.grasp_geometry import grasp_targets
    xyz, valid = organised_points()
    raw = xyz @ Rotation.from_euler('y', 3, degrees=True).as_matrix().T + [0, 0, .004]
    body = np.eye(4)
    body[:3, :3] = Rotation.from_euler('z', 90, degrees=True).as_matrix()
    body[:3, 3] = [.8, -.3, .2]
    down = 110.
    local_bed = np.array([0., BED_CENTER_Y, (BED_ZERO_MM-down)/1000.])
    bed = offset(body, local_bed)
    np.savez(tmp_path/'rgbd.npz', xyz=raw, mask=valid)
    meta = dict(side=side, serial=CAMERA_SERIALS[side], frame=side+'_camera_color_optical_frame',
                time=105., world_camera=bed.tolist())
    (tmp_path/'metadata.json').write_text(json.dumps(meta))
    normal = Rotation.from_euler('y', 3, degrees=True).apply([0., 0., 1.])
    plane = dict(normal=normal.tolist(), d=float(-normal @ (local_bed+[0.,0.,.004])))
    printer = 'printer_'+side
    layout = dict(revision=4, entities=[dict(id=printer, world_transform=body.tolist())])
    measurement = dict(schema='rebot.printer_wrist_bed.v1', surface=printer, side=side, accepted=True,
        layout_revision=4, timestamp=104., bed_down_mm=down, printer_world_transform=body.tolist(),
        observations=[dict(plane=plane)]*3)
    mask, camera, result = prepare(tmp_path, layout, measurement, printer)
    corrected = raw[mask] @ camera[:3,:3].T + camera[:3,3]
    np.testing.assert_allclose(corrected[:,2]-bed[2,3], .045, atol=1e-10)
    registered = json.loads((tmp_path/'registered-metadata.json').read_text())
    np.testing.assert_allclose(registered['world_camera'], camera)
    np.testing.assert_allclose(registered['nominal_world_camera'], bed)
    correction = np.array(result['table_registration']['world_correction'])
    grasp = np.zeros(17); grasp[1]=.04; grasp[3]=.02; grasp[4:13]=np.eye(3).ravel(); grasp[13:16]=raw[18,25]
    original, _ = grasp_targets(grasp, bed, .08)
    aligned, _ = grasp_targets(grasp, camera, .08)
    np.testing.assert_allclose(aligned, correction @ original, atol=1e-10)
    # Reprocessing always starts from raw metadata and never double-corrects.
    np.testing.assert_allclose(prepare(tmp_path, layout, measurement, printer)[1], camera)


def test_wall_crossing_height_crop_is_not_a_second_specimen():
    xyz, valid = organised_points()
    yy, xx = np.mgrid[:25, :5]
    xyz[:25, 38:43] = np.dstack((.10 + xx * .005, -.11 + yy * .0038,
                                .007 + yy / 24 * .107))
    xyz[25, 40] = [.11, -.015, .1199]
    mask, selected = target_mask(xyz, valid, np.eye(4), np.eye(4))
    assert mask.sum() == 72
    assert np.allclose(selected[:, 2], .045)


def test_single_specimen_is_not_blocked_by_small_bed_depth_fragments():
    yy, xx = np.mgrid[:90, :120]
    xyz = np.dstack(((xx - 60) * .002, (yy - 45) * .002, np.zeros_like(xx))).astype(float)
    xyz[35:60, 40:65, 2] = .05
    xyz[15:22, 20:27, 2] = .009
    xyz[65:72, 80:87, 2] = .011
    mask, selected = target_mask(xyz, np.ones(xx.shape, dtype=bool), np.eye(4), np.eye(4))
    assert mask.sum() == 625
    assert np.allclose(selected[:, 2], .05)


def test_side_wall_cut_by_printable_boundary_is_not_another_specimen():
    yy,xx=np.mgrid[:100,:140]
    xyz=np.dstack(((xx-70)*.002,(yy-50)*.002,np.zeros_like(xx))).astype(float)
    xyz[40:65,55:80,2]=.05
    # A tall enclosure strip clipped at the bed XY boundary, but below the
    # maximum height. Its point count prevents the dominant-object fallback.
    xyz[20:90,8:17,2]=np.linspace(.007,.09,70)[:,None]
    mask,selected=target_mask(xyz,np.ones(xx.shape,dtype=bool),np.eye(4),np.eye(4))
    assert mask.sum()==625
    assert np.allclose(selected[:,2],.05)


def test_lattice_rgb_silhouette_recovers_disconnected_depth_surfaces():
    """Actual RTX view formerly retained 32 mm of a 50 mm specimen."""
    from rebot_vr_mock.specimen_collision import fit_specimen_box
    data=np.load(Path(__file__).parent/'fixtures/printer_rgbd/isaac_lattice_fragments.npz')
    mask,_=target_mask(data['xyz'],data['mask'],np.eye(4),np.eye(4),rgb=data['color'])
    box,extent=fit_specimen_box(data['xyz'][mask],margin=0.)
    assert min(extent[:2]) > .048
    assert max(extent[:2]) < .052
    assert np.linalg.norm(box[:2,3]) < .002


@pytest.mark.parametrize('color',[(210,55,25),(25,210,55),(55,25,210)])
def test_lattice_completion_keeps_disjoint_objects_and_bed_out(color):
    y,x=np.mgrid[:100,:100]
    xyz=np.dstack(((x-50)*.001,(y-50)*.001,np.zeros_like(x))).astype(float)
    rgb=np.full(xyz.shape,120,np.uint8)
    xyz[35:65,35:65,2]=.05;rgb[35:65,35:65]=color
    xyz[55:57,35:65,2]=.03;xyz[60:62,35:65,2]=.03
    xyz[35:65,75:79,2]=.04;rgb[35:65,75:79]=color
    valid=np.ones(x.shape,dtype=bool)
    mask,_=target_mask(xyz,valid,np.eye(4),np.eye(4),rgb=rgb,xy_mm=(0.,-.005))
    assert mask[35:65,35:65].all()
    assert not mask[:,70:].any()
    assert not mask[:30].any()


@pytest.mark.parametrize('name', ['right_completion_tail', 'right_edge_returns', 'left_low_contrast_tail'])
def test_recorded_wrist_depth_tails_do_not_enlarge_specimen_footprint(tmp_path, name):
    from rebot_vr_mock.specimen_collision import fit_specimen_box
    fixtures = Path(__file__).parent / 'fixtures/printer_rgbd'
    fixture = json.loads((fixtures / (name + '.json')).read_text())
    with np.load(fixtures / (name + '.npz')) as data:
        np.savez(tmp_path/'rgbd.npz', xyz=data['xyz'], color=data['color'], mask=data['mask'])
        (tmp_path/'metadata.json').write_text(json.dumps(fixture['metadata']))
        mask, camera, _ = prepare(tmp_path, fixture['layout'], fixture['measurement'], fixture['measurement']['surface'])
        points = data['xyz'][mask] @ camera[:3, :3].T + camera[:3, 3]
        _, dimensions = fit_specimen_box(points)
        # These recordings show a 50 mm lattice specimen. The old masks
        # included sparse grey/background tails, reaching 91/115 mm.
        assert .045 < min(dimensions[:2]) < max(dimensions[:2]) < .065
        assert mask.sum() >= .7 * data['original_target'].sum()


def test_wrist_tilt_crossing_zero_at_center_is_corrected_in_the_same_frame():
    from printer_graspnet import observation_support_alignment
    x, y = np.mgrid[-.1:.1:80j, -.1:.1:80j]
    xyz = np.stack([x, y, .09*x], axis=-1)
    mask = np.ones_like(x, bool)
    correction, report = observation_support_alignment(xyz, mask, np.eye(4), np.eye(4))
    assert report['visible_height_p95_m'] > .006
    corrected = xyz @ correction[:3,:3].T + correction[:3,3]
    np.testing.assert_allclose(corrected[...,2], 0, atol=1e-6)
    assert observation_support_alignment(corrected, mask, np.eye(4), np.eye(4)) is None


def test_bed_reflection_in_near_ring_uses_clean_bed_farther_out():
    from printer_graspnet import refine_rgb_silhouette
    from scipy.ndimage import distance_transform_edt
    yy, xx = np.mgrid[:100, :140]
    body = (xx >= 60) & (xx < 95) & (yy >= 30) & (yy < 65)
    tail = (xx >= 40) & (xx < 60) & (yy >= 40) & (yy < 55)
    selected = body | tail
    rgb = np.full((*xx.shape, 3), 125, dtype=np.uint8)
    rgb[distance_transform_edt(~selected) <= 10] = [225, 100, 67]
    rgb[tail] = 125
    z = .05 * body + .025 * tail
    mask = refine_rgb_silhouette(selected, z, np.ones_like(body), rgb)
    np.testing.assert_array_equal(mask, body)
