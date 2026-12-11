"""Saved geometry, survey and preview entry points, without ROS or devices."""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import check_workcell_frames as frames
import workcell_preview as preview
from rebot_vr_mock.utm_scene import UTMSceneModel


@pytest.fixture
def wrist(tmp_path):
    model = ET.fromstring(frames.build_model(frames.data_root() / 'vendor')[0])
    joints = {f'right_joint{i}': .1 * i for i in range(1, 7)}
    poses = frames.fk(model, joints)
    frame = 'right_camera_color_optical_frame'
    data = dict(side='right', serial=frames.CAMERA_SERIALS['right'], frame=frame,
                joints=joints, world_camera=poses[frame].tolist())
    path = tmp_path / 'metadata.json'
    path.write_text(json.dumps(data))
    return model, data, path, poses


def test_saved_registered_capture_compares_nominal_pose_and_catches_old_mount(wrist):
    model, data, path, _ = wrist
    data['nominal_world_camera'] = data['world_camera']
    data['world_camera'] = np.eye(4).tolist()  # simulated table correction
    data['table_registration'] = {}
    path.write_text(json.dumps(data))
    assert frames.capture_poses(model, path)[0]['matches_model']
    data['nominal_world_camera'][0][3] += .1
    path.write_text(json.dumps(data))
    audit, _ = frames.capture_poses(model, path)
    assert not audit['matches_model']
    assert audit['translation_delta_mm'] == pytest.approx(100)
    del data['joints']['right_joint2']
    path.write_text(json.dumps(data))
    with pytest.raises(KeyError):
        frames.capture_poses(model, path)


def test_cli_checks_tcp_wrist_and_front_points_in_same_world(wrist, capsys):
    _, _, path, poses = wrist
    front = np.eye(4)
    front[:3, :3] = Rotation.from_euler('x', 180, degrees=True).as_matrix()
    front[:3, 3] = [.4, 0., .9]
    pt = np.array([.02, .03, .32, 1.])
    tcp = poses['right_tcp'][:3, 3] * 1000
    wrist_point = (poses['right_camera_color_optical_frame'] @ pt)[:3] * 1000
    survey = dict(schema='rebot.frame-survey.v1',
                  front={'serial':'262522301213', 'world_from_color_optical':front.tolist()},
                  samples=[dict(frame='right_tcp', gripper='soft', capture=path.name, survey_world_mm=tcp.tolist()),
                           dict(frame='right_camera_color_optical_frame', capture=path.name,
                                optical_point_m=pt[:3].tolist(), survey_world_mm=wrist_point.tolist()),
                           dict(frame='front_camera_color_optical_frame', optical_point_m=pt[:3].tolist(),
                                survey_world_mm=[420, -30, 580])])
    file = path.with_name('survey.json')
    file.write_text(json.dumps(survey))
    args = ['--survey', str(file), '--max-error-mm', '1']
    assert frames.main(args) == 0
    assert json.loads(capsys.readouterr().out)['survey']['all_within_limit']
    survey['samples'][0]['survey_world_mm'][0] += 4
    file.write_text(json.dumps(survey))
    assert frames.main(args) == 1
    assert json.loads(capsys.readouterr().out)['survey']['samples'][0]['error_mm'] == pytest.approx(4)
    del survey['front']
    file.write_text(json.dumps(survey))
    with pytest.raises(SystemExit) as exc:
        frames.main(args)
    assert exc.value.code == 2


def test_preview_start_repairs_old_default_manifest_and_preserves_custom_export(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, 'DEFAULT_ASSETS', tmp_path)
    monkeypatch.setattr(preview, 'ThreadingHTTPServer', lambda *args: SimpleNamespace(
        serve_forever=lambda: None, server_close=lambda: None))
    monkeypatch.setattr(sys, 'argv', ['workcell_preview.py'])
    preview.main()  # fresh workspace
    manifest = tmp_path / 'workcell.json'
    manifest.write_text('{"old_flat_mount": true}')
    preview.main()
    data = json.loads(manifest.read_text())
    assert np.array(data['utm_base']).reshape(4, 4).T == pytest.approx(UTMSceneModel().base)
    joints = {j['child']: j for j in data['robot']['joints']}
    assert joints['right_base_link']['transform'][12:15] == pytest.approx([.185, -.263077905, .056922096])
    assert 'right_robot45_support' in joints
    custom = tmp_path / 'snapshot'
    custom.mkdir()
    (custom / 'workcell.json').write_text('kept')
    monkeypatch.setattr(sys, 'argv', ['workcell_preview.py', '--assets', str(custom)])
    preview.main()
    assert (custom / 'workcell.json').read_text() == 'kept'


def test_surveyed_deck_corners_present_in_world_collision_mesh():
    m = UTMSceneModel()
    vertices = m.collision_mesh('Fixed', m.gap_mm)[0]
    # On the cabinet the four side planes meet. The deck has a beveled top edge.
    deck_top = vertices[np.isclose(vertices[:, 2], m.k['deck_height']+m.base[2,3])]
    for x in (-.755, -.005):
        for y in (-.45, .47):
            assert np.any(np.all(np.isclose(vertices[:, :2], [x, y], atol=1e-7), axis=1))
            assert np.min(np.linalg.norm(deck_top[:, :2] - [x, y], axis=1)) < .002
