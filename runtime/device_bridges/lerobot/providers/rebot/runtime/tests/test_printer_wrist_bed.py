import json
import time
from io import BytesIO

import numpy as np
import pytest

import grasp_bed_refresh
import printer_wrist_bed as bed
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS


def workcell():
    printer = np.eye(4)
    printer[:3, :3] = [[0., 1., 0.], [-1., 0., 0.], [0., 0., 1.]]
    printer[:3, 3] = [.87, .26, .194]
    return dict(revision=17, entities=[
        dict(id='printer_left', world_transform=printer.tolist(), state={'bed_down_mm': 106.}),
    ])


def make_burst(tmp_path, heights=(.2198, .2203, .2201), *, camera_edit=None, stamp_edit=None):
    layout = workcell()
    printer = np.array(layout['entities'][0]['world_transform'])
    camera = bed.camera_candidates(layout, 'printer_left')[0].copy()
    if camera_edit:
        camera_edit(camera)
    camera_local = np.linalg.inv(printer) @ camera
    folders = []
    h, w, fx, fy = 240, 320, 220., 220.
    ppx, ppy = w / 2, h / 2
    y, x = np.indices((h, w))
    rays = np.stack(((x-ppx)/fx, (y-ppy)/fy, np.ones_like(x)), axis=-1)
    local_rays = rays @ camera_local[:3, :3].T
    joints = {f'{side}_joint{i}': 0. for side in ('left', 'right') for i in range(1, 7)}
    for index, height in enumerate(heights):
        with np.errstate(divide='ignore', invalid='ignore'):
            depth = (height-camera_local[2, 3])/local_rays[..., 2]
            printer_points = local_rays*depth[..., None]+camera_local[:3, 3]
        mask = ((depth >= .07) & (depth <= .5) & (abs(printer_points[..., 0]) < .12)
                & (printer_points[..., 1] > -.13) & (printer_points[..., 1] < .10))
        xyz = rays * np.where(mask, depth, 0.)[..., None]
        rgb = np.full(xyz.shape, 125, dtype=np.uint8)
        # Red specimen and few stray depth samples over the bed.
        rgb[165:175, 150:170] = [200, 10, 10]
        xyz[176:180, 175:180, 1] += .02
        stamp = 100 + .2 * index
        meta = dict(side='left', serial=CAMERA_SERIALS['left'], frame='left_camera_color_optical_frame',
                    time=stamp+.04, feedback_time=stamp+.02, frame_received_time=stamp, joints=joints,
                    world_camera=camera.tolist(), intrinsics=[fx, fy, ppx, ppy])
        if stamp_edit:
            stamp_edit(index, meta)
        folder = tmp_path / f'capture-{index}'
        folder.mkdir()
        np.savez(folder / 'rgbd.npz', xyz=xyz, color=rgb, mask=mask)
        (folder / 'metadata.json').write_text(json.dumps(meta))
        folders.append(folder)
    return layout, folders


def test_upright_exterior_wrist_aims_mounted_camera_at_rotated_bed():
    layout = workcell()
    body = np.array(layout['entities'][0]['world_transform'])
    views = bed.camera_candidates(layout, 'printer_left')
    assert 2 <= len(views) <= 30
    for world_camera in views:
        camera = np.linalg.inv(body) @ world_camera
        local_tcp = camera @ np.linalg.inv(bed.nominal_tcp_camera('left'))
        assert local_tcp[1, 3] == pytest.approx(bed.FRONT_Y - min(
            bed.TCP_STANDOFFS, key=lambda setback: abs(bed.FRONT_Y - setback - local_tcp[1, 3])))
        assert local_tcp[:3, 2] == pytest.approx([0., 0., 1.], abs=1e-8)
        assert camera[1, 2] > .8
        assert camera[2, 2] == pytest.approx(-.5122, abs=.002)
        assert np.linalg.det(camera[:3, :3]) == pytest.approx(1.)
        _, height = bed._printer(layout, 'printer_left')
        assert bed._require_view(world_camera, body, world_camera, bed_height=height) == pytest.approx(camera)


def test_replay_recovers_plane_in_printer_frame(tmp_path):
    layout, folders = make_burst(tmp_path)
    result = bed.measure_bed(layout, 'printer_left', 'left', folders)
    assert result['schema'] == 'rebot.printer_wrist_bed.v1'
    assert result['surface'] == 'printer_left'
    assert result['layout_revision'] == 17
    assert result['observed_bed_down_mm'] == {'printer_left': pytest.approx(122.1, abs=.3)}
    assert result['bed_down_mm'] == pytest.approx(122.1, abs=.3)
    assert result['valid_frames'] == 3
    assert result['printer_world_transform'] == layout['entities'][0]['world_transform']
    assert all(f['plane']['points'] >= 80 for f in result['observations'])


@pytest.mark.parametrize('side', ['left', 'right'])
def test_pickup_measures_its_single_frame_without_repeatability_gate(tmp_path, side):
    layout, folders = make_burst(tmp_path, heights=(.220,))
    printer = 'printer_' + side
    layout['entities'][0]['id'] = printer
    meta = json.loads((folders[0]/'metadata.json').read_text())
    meta.update(side=side, serial=CAMERA_SERIALS[side], frame=side+'_camera_color_optical_frame')
    (folders[0]/'metadata.json').write_text(json.dumps(meta))

    result = bed.measure_pickup_bed(layout, printer, side, folders[0], now=100.1)

    assert result['accepted'] is True
    assert result['valid_frames'] == 1
    assert result['consistency_checked'] is False
    assert result['bed_down_mm'] == pytest.approx(122.2, abs=.3)
    assert result['timestamp'] == meta['frame_received_time']
    assert result['side'] == side and result['surface'] == printer
    assert len(result['observations']) == 1
    assert result['observations'][0]['capture'] == str(folders[0].resolve())
    assert result['issues'] == []
    with pytest.raises(ValueError, match='three distinct'):
        bed.measure_bed(layout, printer, side, folders)


def test_single_pickup_frame_still_needs_an_observed_plane(tmp_path):
    layout, folders = make_burst(tmp_path, heights=(.220,))
    with np.load(folders[0]/'rgbd.npz') as frame:
        values = dict(frame)
    values['mask'][:] = False
    np.savez(folders[0]/'rgbd.npz', **values)
    with pytest.raises(ValueError, match='depth plane'):
        bed.measure_pickup_bed(layout, 'printer_left', 'left', folders[0])


def test_bed_height_uses_same_anchor_when_visible_patch_changes(tmp_path):
    layout, folders = make_burst(tmp_path, heights=(.220, .220, .220))
    body = np.asarray(layout['entities'][0]['world_transform'])
    normal = np.array([-.035, -.028, 1.])
    offset = -.220 + .028 * bed.BED_CENTER_Y
    for folder, left_half in zip(folders, (True, False, None)):
        meta = json.loads((folder/'metadata.json').read_text())
        camera = np.linalg.inv(body) @ np.asarray(meta['world_camera'])
        with np.load(folder/'rgbd.npz') as frame:
            xyz, color, mask = (frame[key].copy() for key in ('xyz', 'color', 'mask'))
        rays = xyz / np.where(xyz[..., 2:3] != 0, xyz[..., 2:3], 1.)
        local_rays = rays @ camera[:3, :3].T
        depth = -(camera[:3, 3] @ normal + offset) / np.where(
            mask, local_rays @ normal, 1.)
        xyz = rays * depth[..., None]
        local = xyz @ camera[:3, :3].T + camera[:3, 3]
        if left_half is not None:
            mask &= local[..., 0] < -.035 if left_half else local[..., 0] > .035
        np.savez(folder/'rgbd.npz', xyz=xyz, color=color, mask=mask)
    result = bed.measure_bed(layout, 'printer_left', 'left', folders)
    assert result['frame_std_mm'] < .1
    assert [f['height_above_support_mm'] for f in result['observations']] == pytest.approx([220.]*3, abs=.1)


@pytest.mark.parametrize('center,expected_y', [(-.010, .080), (-.048, -.160)])
def test_wrist_plane_crop_follows_bed_center_not_enclosure(tmp_path, monkeypatch, center, expected_y):
    monkeypatch.setattr(bed, 'BED_CENTER_Y', center)
    xyz = np.zeros((4, 4, 3))
    xyz[..., 2] = .2
    xyz[:2, :, 1] = -.160
    xyz[2:, :, 1] = .080
    np.savez(tmp_path/'rgbd.npz', xyz=xyz, color=np.full((4, 4, 3), 125, np.uint8),
             mask=np.ones((4, 4), bool))
    selected = []

    def fit(points, *_args):
        selected.extend(points.tolist())
        return {'plane': {'rms_mm': 0., 'normal': [0., 0., 1.], 'd': -.2}}

    bed._measure_frame(tmp_path, np.array([100., 100., 2., 2.]), np.eye(4), fit)
    assert len(selected) == 2
    assert np.asarray(selected)[:, 1] == pytest.approx([expected_y, expected_y])


def test_replay_rejects_wrong_view(tmp_path):
    def rotate(camera):
        camera[:3, :3] @= np.diag([-1., 1., -1.])
    layout, folders = make_burst(tmp_path, camera_edit=rotate)
    with pytest.raises(ValueError, match='exterior printer view'):
        bed.measure_bed(layout, 'printer_left', 'left', folders)


def test_live_measurement_rejects_old_capture_and_replay_rejects_a_stale_joint_sample(tmp_path):
    def stale(index, meta):
        if index == 0:
            meta['feedback_time'] -= 1
    layout, folders = make_burst(tmp_path, stamp_edit=stale)
    with pytest.raises(ValueError, match='synchronized D405'):
        bed.measure_bed(layout, 'printer_left', 'left', folders)
    with pytest.raises(ValueError, match='fresh D405'):
        bed.measure_bed(layout, 'printer_left', 'left', folders, now=200.)


def test_replay_rejects_repeated_or_inconsistent_capture(tmp_path):
    layout, folders = make_burst(tmp_path, (.2198, .2271, .2201))
    with pytest.raises(ValueError, match='distinct'):
        bed.measure_bed(layout, 'printer_left', 'left', [folders[0], folders[0], folders[2]])
    with pytest.raises(ValueError, match='disagree'):
        bed.measure_bed(layout, 'printer_left', 'left', folders)
    reading = bed.measure_bed(layout, 'printer_left', 'left', folders, require_consistency=False)
    assert reading['accepted']
    assert reading['consistency_checked'] is False
    assert reading['height_above_support_mm'] == pytest.approx(220.1, abs=.3)
    assert reading['frame_std_mm'] > 2.
    assert reading['measurement_warnings']


def test_checked_bed_write_requires_current_layout_and_moveit_ack(tmp_path, monkeypatch):
    layout = dict(revision=17, entities=[dict(id='printer_left', state={'bed_down_mm': 106.}),
                                        dict(id='printer_right', state={'bed_down_mm': 95.})])
    now = time.time()
    reading = dict(surface='printer_left', layout_revision=17, timestamp=now,
                   observed_bed_down_mm={'printer_left': 122.1})
    folder = tmp_path / '.runtime/workcell-scene'
    folder.mkdir(parents=True)
    ack = folder / 'moveit-status.json'
    events = []

    def urlopen(arg, timeout):
        if isinstance(arg, str):
            return BytesIO(json.dumps(dict(layout=layout, etag='layout-17')).encode())
        assert arg.get_method() == 'POST'
        payload = json.loads(arg.data)
        assert payload['etag'] == 'layout-17'
        assert payload['layout']['entities'][0]['state']['bed_down_mm'] == 122.1
        assert payload['layout']['entities'][1] == layout['entities'][1]
        events.append('write')
        ack.write_text(json.dumps(dict(revision=17, source_revision=17, bed_revision=1, source_bed_revision=1,
                                       state='connected', timestamp=now,
                                       objects=['ax4lab_printer_left_bed_z', 'ax4lab_printer_left_fixed'])))
        return BytesIO(json.dumps(dict(layout={**payload['layout'], 'bed_revision': 1})).encode())

    monkeypatch.setattr(grasp_bed_refresh.urllib.request, 'urlopen', urlopen)
    result = grasp_bed_refresh.apply_bed_measurement(tmp_path, reading)
    assert (result['revision'], result['bed_revision']) == (17, 1)
    assert result['changed'] == {'printer_left': 122.1}
    assert events == ['write']
    with pytest.raises(ValueError, match='current layout'):
        grasp_bed_refresh.apply_bed_measurement(tmp_path, {**reading, 'layout_revision': 16})
    assert events == ['write']


def test_replay_rejects_reused_joint_feedback(tmp_path):
    def reuse(_index, meta):
        meta['feedback_time'] = 100.42
        meta['time'] = 100.44
    layout, folders = make_burst(tmp_path, stamp_edit=reuse)
    with pytest.raises(ValueError, match='Distinct D405 joint feedback'):
        bed.measure_bed(layout, 'printer_left', 'left', folders)


def test_moveit_ack_waits_for_the_bed_objects_and_revision(tmp_path):
    now = time.time()
    folder = tmp_path / '.runtime/workcell-scene'
    folder.mkdir(parents=True)
    ack = folder / 'moveit-status.json'
    applied = dict(revision=18, source_revision=18, state='pending', message='Waiting for utm', timestamp=now,
                   objects=['ax4lab_printer_left_bed_z', 'ax4lab_printer_left_fixed'])
    ack.write_text(json.dumps(applied))
    grasp_bed_refresh.require_moveit_revision(tmp_path, 18, 'printer_left')
    for change in [dict(state='error'), dict(source_revision=19), dict(timestamp=now-20), dict(objects=[])]:
        ack.write_text(json.dumps({**applied, **change}))
        with pytest.raises(RuntimeError, match='acknowledged'):
            grasp_bed_refresh.require_moveit_revision(tmp_path, 18, 'printer_left')


def test_standalone_replay_prints_views_and_writes_measurement(tmp_path):
    import subprocess
    import sys

    layout, folders = make_burst(tmp_path)
    layout_path = tmp_path / 'layout.json'
    layout_path.write_text(json.dumps(layout))
    args = [sys.executable, str(bed.ROOT/'tools/printer_wrist_bed.py'), '--layout', str(layout_path),
            '--printer', 'printer_left']
    plan = json.loads(subprocess.check_output(args, text=True))
    assert plan['layout_revision'] == 17 and len(plan['camera_candidates']) > 1
    output = tmp_path / 'bed.json'
    subprocess.run([*args, '--side', 'left', '--output', str(output),
                    *(arg for folder in folders for arg in ('--capture', str(folder)))], check=True)
    measured = json.loads(output.read_text())
    assert measured['bed_down_mm'] == pytest.approx(122.1, abs=.3)
    assert measured['surface'] == 'printer_left'
    assert measured['layout_revision'] == 17
