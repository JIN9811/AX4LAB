"""Reject existing placement impossibilities before paying for pickup paths."""
from types import SimpleNamespace as NS
from pathlib import Path
import json
import threading
import time

import numpy as np
import pytest

pytest.importorskip('moveit_msgs')
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import SolidPrimitive
from scan_motion import pose
from rebot_vr_mock.grasp_search import Region
import mtc_printer_pick as pickup
import scale_transfer_geometry as geometry


@pytest.fixture(autouse=True)
def isolate_recording_markers(monkeypatch, tmp_path):
    # Offline planning tests can run alongside an active physical recording.
    # Keep their phase events off the real recorder's datagram socket.
    import skill_markers
    monkeypatch.setattr(skill_markers, 'BUS', tmp_path / 'recorder')


def supports():
    return {
        'scale_pan': Region(.695, -.039, 0., .130, surface='scale_pan', z=.283, circle=True),
        'utm_platen': Region(-.285, .010, 0., .148, surface='utm_platen', z=.085,
                             circle=True, ceiling=.367),
    }


def test_recorded_rejected_routes_are_removed_but_successful_contact_survives():
    data = json.loads((Path(__file__).parent / 'fixtures/printer_placement_geometry.json').read_text())
    world = np.asarray(data['world_box'])
    scale, utm = Region(**data['scale']), Region(**data['utm'])
    for contact in data['contacts']:
        assert geometry.scale_transfer_supported(np.linalg.inv(contact['target']) @ world,
            world, data['dimensions'], scale, utm, 'right', .03) is contact['supported']


@pytest.mark.parametrize('side', ['left', 'right'])
def test_early_geometry_keeps_feasible_and_near_boundary_contacts(side):
    scale, utm = supports().values()
    reference = np.eye(4)
    relative = np.eye(4)
    for offset, expected in [(-.035, False), (-.010, True), (-.02475, True)]:
        relative[0, 3] = offset
        assert geometry.scale_transfer_supported(relative, reference, [.060, .060, .050],
                                                  scale, utm, side, .030) is expected
    # This boundary contact exceeds the real 62 mm footprint radius by
    # 0.43 mm. Keep it for the existing solve using the actual IK endpoint.
    with pytest.raises(RuntimeError, match='no supported reachable'):
        geometry.scale_transfer_candidates(relative, reference, [.060, .060, .050],
                                            scale, utm, side, .030, aligned_placements=True)
    assert scale.size == .130 and utm.size == .148 and utm.ceiling == .367


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('connected', [False, True])
def test_native_pick_only_sees_placeable_contacts_when_weighing_is_connected(monkeypatch, tmp_path, side, connected):
    world = np.eye(4); world[:3, 3] = [.8, -.3 if side == 'right' else .3, .32]
    choices, targets = [], {}
    for i, offset in enumerate((.035, .010, .010, .02475)):
        target = world.copy(); target[0, 3] += offset
        choices.append(dict(index=i))
        targets[i] = (i, target, False, .08 if i != 2 else .06)
    obj = CollisionObject(pose=pose(world), primitive_poses=[pose(np.eye(4))],
                          primitives=[SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.060, .060, .050])])
    regions = supports()
    calls = []
    node = NS(run_dir=tmp_path, side=side, stop_event=threading.Event(), specimen_world=world,
              pick_object=obj, route_scene=lambda: NS(robot_state=None), publish=lambda: None,
              state=lambda _: (None, {}), log=lambda *a, **kw: None,
              read_search_surface=lambda name: (regions[name], 1))
    view = NS(region=Region(.8, world[1, 3], 0., .256, surface='printer_'+side, z=.295),
              revision=1, bed_revision=1)
    monkeypatch.setattr(pickup, '_checked_layout', lambda *a: {})
    monkeypatch.setattr(pickup, '_printer', lambda *a: (np.eye(4), None))
    monkeypatch.setattr(pickup, 'environment_snapshot', lambda *a: ())
    monkeypatch.setattr(pickup, 'graspnet_observation', lambda *a: (None, choices, targets, 100))
    monkeypatch.setattr(pickup, 'prepare_continuation', lambda *a: None)
    def solve(*a, candidates, **kw):
        calls.append([c['index'] for c in candidates])
        return candidates[0]['index'], ['path'], {'arm_stages': ['grasp'], 'mtc_graph': {}}
    monkeypatch.setattr(pickup, 'plan_segments', solve)
    continuation = {'mtc': {'grasp_profile': 'weigh_transfer'}} if connected else None
    pickup.specimen_route(node, NS(printer='printer_'+side), view, {}, (1., 1.),
                         capture=(tmp_path, {'joints': {}, 'time': time.time()}),
                         physical=False, continuation=continuation)
    assert calls == ([[1, 2, 3]] if connected else [[0, 1, 2, 3]])
    # Repeated approach distances and original target records stay available.
    assert [c['index'] for c in choices] == [0, 1, 2, 3]
    assert obj.pose == pose(world)


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('outcome', ['success', 'no_route', 'no_placement', 'disconnected'])
def test_printer_bite_priority_reuses_one_capture(monkeypatch, tmp_path, side, outcome):
    # Reproduce an inclined insertion. World X differs from the TCP bite.
    from scipy.spatial.transform import Rotation
    printer = 'printer_' + side
    world = np.eye(4)
    world[:3, 3] = [.800, .297 if side == 'left' else -.297, .308]
    targets = {}
    for i, (bite, gap) in enumerate(((.024, .08), (.012, .08), (.024, .04), (.012, .04))):
        target = world.copy()
        target[:3, :3] = Rotation.from_euler('y', 15, degrees=True).as_matrix()
        target[0, 3] += bite / target[0, 0]
        targets[i] = (i, target, False, gap)
    node = NS(run_dir=tmp_path, side=side, stop_event=threading.Event(), specimen_world=world,
              pick_object=NS(primitives=[NS(dimensions=[.05]*3)]), route_scene=lambda: NS(robot_state=None),
              state=lambda _: (None, {}), log=lambda *a, **kw: None, publish=lambda: None)
    view = NS(region=Region(.8, world[1, 3], 0., .256, surface=printer, z=.283),
              revision=1, bed_revision=1)
    calls, exposures = [], []
    def observe(*args):
        exposures.append(args[1])
        return None, [dict(index=i) for i in targets], targets, 100
    def solve(*args, candidates, **kwargs):
        indices = [c['index'] for c in candidates]
        calls.append(indices)
        if outcome == 'disconnected':
            raise RuntimeError('lost connection')
        if outcome == 'no_route' and 1 in indices:
            raise RuntimeError('MTC planning failed: no complete candidate')
        # The last candidate in a concurrent batch finishes first.
        return indices[-1], [indices[-1]], dict(arm_stages=['grasp'], mtc_graph={})
    def place(node, job, specimen, scene, paths, report, closed):
        if outcome == 'no_placement' and paths[0] == 3:
            raise RuntimeError('MTC planning failed: no placement for this grasp')
    monkeypatch.setattr(pickup, '_checked_layout', lambda *a: {})
    monkeypatch.setattr(pickup, '_printer', lambda *a: (np.eye(4), None))
    monkeypatch.setattr(pickup, 'environment_snapshot', lambda *a: ())
    monkeypatch.setattr(pickup, 'graspnet_observation', observe)
    monkeypatch.setattr(pickup, 'prepare_continuation', place)
    monkeypatch.setattr(pickup, 'plan_segments', solve)
    def plan():
        return pickup.specimen_route(node, NS(printer=printer), view, {}, (1., 1.),
            capture=(tmp_path, {'joints': {}, 'time': time.time()}), physical=False,
            continuation={'mtc': {'grasp_profile': 'weigh_transfer', 'table_regrasp': {}}})
    if outcome == 'disconnected':
        with pytest.raises(RuntimeError, match='lost connection'):
            plan()
    else:
        assert plan()[3]['grasp'] == (3 if outcome == 'success' else 2)
    assert calls == ([[1, 3], [0, 2]] if outcome in ('no_route', 'no_placement') else [[1, 3]])
    assert exposures == [tmp_path]
