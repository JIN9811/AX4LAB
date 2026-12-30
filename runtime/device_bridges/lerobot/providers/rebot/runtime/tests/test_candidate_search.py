"""Remaining grasp/placement candidates must survive earlier planning failures."""
from types import SimpleNamespace as NS
import threading

import numpy as np
import pytest

pytest.importorskip('moveit_msgs')


@pytest.mark.parametrize('case', ['fresh', 'still_blocked', 'solid', 'planning_failure', 'canceled'])
def test_stationary_auto_reset_can_reobserve_one_uncertain_platen_edge(monkeypatch, tmp_path, case):
    import mtc_printer_pick as pickup
    y, x = np.indices((10, 10))
    body = np.column_stack((x.ravel(), y.ravel(), (7 + 8*((x+y) % 2)).ravel())) * .001
    if case == 'solid':
        body[:, 2] = .010
    def check():
        if case == 'canceled':
            raise RuntimeError('Canceled')
    node = NS(region=NS(surface='utm_platen', z=0.), side='right', platen_obstacles=[body],
              require_current_surface=lambda: None, assert_scan_empty=lambda: None, pick_check=check,
              log=lambda *a, **kw: None)
    captures, attempts = [], []
    def observe(n, side, path):
        captures.append(path)
        return {'joints': {}, 'new': True}
    def solve(*args, **kwargs):
        attempts.append(kwargs['capture'])
        if case == 'planning_failure':
            raise RuntimeError('planning failure')
        if case == 'fresh' and len(attempts) == 2:
            assert kwargs['capture'][1]['new'] and 'scene_pending' not in kwargs
            return 'solved'
        raise pickup.PlatenOverlap('overlap')
    monkeypatch.setattr(pickup, 'capture_frame', observe)
    monkeypatch.setattr(pickup, 'set_phase', lambda *a: None)
    monkeypatch.setattr(pickup, 'confirm_start', lambda *a, **k: None)
    monkeypatch.setattr(pickup, '_solve_specimen_route', solve)
    def plan():
        return pickup.specimen_route(node, None, node, None, None, physical=True, scene_pending=object(),
            continuation={'mtc': {'grasp_profile': 'held_place'}}, capture=(tmp_path/'view', {'joints': {}}))
    if case == 'fresh':
        assert plan() == 'solved'
    else:
        with pytest.raises(RuntimeError, match={'planning_failure':'planning failure',
                                               'canceled':'Canceled'}.get(case,'overlap')):
            plan()
    assert len(captures) == (1 if case in ('fresh','still_blocked') else 0)
    assert len(attempts) == 1 + len(captures)


def test_reset_reobserves_before_a_component_can_be_selected(monkeypatch, tmp_path):
    import mtc_printer_pick as pickup
    import utm_setdown
    seen = []
    def ambiguous(node, folder, region, reference):
        seen.append(folder.name)
        raise ValueError('Multiple bodies have GraspNet contacts')
    monkeypatch.setattr(pickup, 'platen_observation', ambiguous)
    monkeypatch.setattr(utm_setdown, 'coordinate_pick', lambda *a: None)
    monkeypatch.setattr(pickup, 'capture_frame', lambda *a: {'joints': {}})
    monkeypatch.setattr(pickup, 'set_phase', lambda *a: None)
    monkeypatch.setattr(pickup, 'confirm_start', lambda *a, **kw: None)
    node = NS(region=NS(surface='utm_platen', z=0.), side='left',
              require_current_surface=lambda: None, assert_scan_empty=lambda: None, pick_check=lambda: None,
              log=lambda *a, **kw: None)
    with pytest.raises(pickup.PlatenContactUncertain, match='Multiple bodies'):
        pickup.specimen_route(node, None, node, None, None, physical=True,
                              continuation={'mtc': {'grasp_profile': 'held_place'}},
                              capture=(tmp_path/'view', {'joints': {}}))
    assert seen == ['view', 'view-recheck']


def test_reset_rechecks_an_edge_outside_the_load_before_planning(monkeypatch, tmp_path):
    import mtc_printer_pick as pickup
    y, x = np.indices((10, 10))
    edge = np.column_stack((x.ravel(), y.ravel() + 40, (7 + 8*((x+y) % 2)).ravel())) * .001
    node = NS(region=NS(surface='utm_platen', z=0.), side='right', platen_obstacles=[],
              require_current_surface=lambda: None, assert_scan_empty=lambda: None, pick_check=lambda: None,
              pick_object=NS(primitives=[NS(dimensions=[.05]*3)]), specimen_world=np.eye(4),
              log=lambda *a, **kw: None)
    folders = []
    def observe(n, folder, region, reference):
        folders.append(folder.name)
        n.platen_obstacles = [edge]
        return None, [], {}, 84
    monkeypatch.setattr(pickup, 'reset_platen_observation', observe)
    monkeypatch.setattr(pickup, 'capture_frame', lambda *a: {'joints': {}})
    monkeypatch.setattr(pickup, 'set_phase', lambda *a: None)
    monkeypatch.setattr(pickup, 'confirm_start', lambda *a, **kw: None)
    # The second observation goes through the normal planner exactly once.
    with pytest.raises(RuntimeError, match='No collision-free reachable grasp'):
        pickup.specimen_route(node, None, node, None, None, physical=True,
                              continuation={'mtc': {'grasp_profile': 'held_place'}},
                              capture=(tmp_path/'view', {'joints': {}}))
    assert folders == ['view', 'view-recheck']
    assert node.platen_obstacles[0] is edge


@pytest.mark.parametrize('elapsed', [0., 120., 180.])
def test_printer_reaches_fourth_placeable_grasp_without_a_global_deadline(monkeypatch, tmp_path, elapsed):
    import mtc_printer_pick as pickup
    from rebot_vr_mock.grasp_search import Region
    region = Region(.8, -.3, 0., .256, surface='printer_right', z=.3)
    choices = [dict(index=i) for i in range(4)]
    targets = {}
    for i in range(4):
        pose = np.eye(4); pose[0, 3] = .8 + i * .001
        from scipy.spatial.transform import Rotation
        pose[:3,:3] = Rotation.from_euler('Y',10,degrees=True).as_matrix()
        targets[i] = (i, pose, False, .08)
    node = NS(run_dir=tmp_path, side='right', model=None, stop_event=threading.Event(),
              specimen_world=np.eye(4), pick_object=NS(primitives=[NS(dimensions=[.05]*3)]),
              route_scene=lambda: NS(robot_state=None), publish=lambda: None,
              state=lambda _: (None, {}),
              log=lambda *a, **kw: None)
    view = NS(region=region, revision=1, bed_revision=1)
    monkeypatch.setattr(pickup, '_checked_layout', lambda *a: {})
    monkeypatch.setattr(pickup, '_printer', lambda *a: (np.eye(4), None))
    monkeypatch.setattr(pickup, 'capture_frame', lambda *a: pytest.fail('Route must reuse its observation frame'))
    monkeypatch.setattr(pickup, 'environment_snapshot', lambda *a: ())
    monkeypatch.setattr(pickup, 'graspnet_observation', lambda *a: (None, choices, targets, 100))
    clock = [101.]
    monkeypatch.setattr(pickup.time, 'time', lambda: clock[0])
    def solve(*a, candidates, **kw):
        clock[0] += elapsed / 4
        winner = candidates[0]['index']
        return winner, [winner], {'arm_stages':['grasp'], 'mtc_graph':{}}
    def continuation(node, job, specimen, scene, paths, report, closed):
        if paths[0] != 3:
            raise RuntimeError('MTC planning failed: no placement for this grasp')
    monkeypatch.setattr(pickup, 'plan_segments', solve)
    monkeypatch.setattr(pickup, 'prepare_continuation', continuation)
    result = pickup.specimen_route(node, NS(printer='printer_right'), view, {}, (1.,1.),
                                   capture=(tmp_path, {'joints': {}, 'time': 100.}),
                                   physical=False, continuation={})
    assert result[3]['grasp'] == 3


@pytest.mark.parametrize('error', ['Collision on final left_arm trajectory at 0.29 s',
                                   'Specimen falls outside open jaw width', 'lost connection'])
def test_platen_reselects_only_for_candidate_errors_before_approach(monkeypatch, tmp_path, error):
    import mtc_printer_pick as pickup
    from rebot_vr_mock.grasp_search import Region
    region = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    node = NS(region=region, side='left', stop_event=threading.Event(), specimen_world=np.eye(4),
              pick_object=NS(primitives=[NS(dimensions=[.05]*3)]), platen_bounds={},
              route_scene=lambda: NS(robot_state=None), log=lambda *a, **kw: None)
    targets = {}
    for i, x in enumerate((.1, .1, .11)):
        pose = np.eye(4)
        pose[0, 3] = x
        targets[i] = (i, pose, False, .08)
    choices = [dict(index=i) for i in targets]
    checked = []
    def solve(*a, candidates, **kw):
        winner = candidates[0]['index']
        return winner, [winner]*5, {'arm_stages':pickup.ARM_STAGES, 'mtc_graph':{}}
    def check(node, specimen, closed, route, *a, **kw):
        checked.append(route['grasp'])
        if not route['grasp']:
            if error == 'Specimen falls outside open jaw width':
                raise pickup.PlatenContactDoesNotFit('MTC planning failed: ' + error)
            raise RuntimeError('MTC planning failed: ' + error)
    for name in ('confirm_start', 'set_phase', 'select_planned_grasp', 'environment_snapshot'):
        monkeypatch.setattr(pickup, name, lambda *a, **kw: None)
    monkeypatch.setattr(pickup, 'platen_observation', lambda *a: (None, choices, targets, 100))
    monkeypatch.setattr(pickup, 'platen_lift', lambda *a: .005)
    monkeypatch.setattr(pickup, 'plan_segments', solve)
    monkeypatch.setattr(pickup, 'prepare_platen_return', check)
    def plan():
        return pickup.specimen_route(node, NS(home_path=object()), node, {}, (1., 1.),
                                     capture=(tmp_path, {'joints': {}}), physical=False)
    if error == 'lost connection':
        with pytest.raises(RuntimeError, match=error):
            plan()
        assert checked == [0]
    else:
        assert plan()[3]['grasp'] == 2
        assert checked == [0, 2]


def test_raw_grasp_candidates_after_sixty_are_retained():
    from graspnet_mtc_pick import grasp_choices
    candidates=[]
    for i in range(40):
        row=np.zeros(17); row[1]=.05
        pose=np.eye(4); pose[0,3]=i*.001
        candidates.append((row,pose,pose.copy(),{}))
    choices,targets=grasp_choices(candidates)
    assert any(targets[c['index']][0] == 39 for c in choices)


def test_scale_candidates_include_late_supported_placement_headings():
    from scale_transfer_geometry import scale_transfer_candidates
    from rebot_vr_mock.grasp_search import Region
    scale=Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    utm=Region(-.2,-.01,0.,.15,surface='utm_platen',z=.086,circle=True,ceiling=.15)
    choices,details=scale_transfer_candidates(np.eye(4),np.eye(4),[.05]*3,scale,utm,'right',.025)
    assert any(np.isclose(v['utm']['yaw'],np.deg2rad(345)) for v in details.values())


def test_weigh_rank_retains_all_candidates_and_uses_solved_seeds(monkeypatch):
    import graspnet_mtc_pick as planner
    candidates = [{'index': i} for i in range(121)]
    ranked = [dict(candidates[-1], carry_seed=[.1]*6), *candidates[:-1]]
    calls = []
    def solve(node, phase, **goals):
        calls.append(goals)
        if goals.get('rank_only'):
            assert goals['candidates'] == candidates
            return dict(candidates=ranked, unique_goals=12, feasible_pairs=1)
        assert goals['candidates'][0]['index'] == 120
        assert goals['candidates'][0]['carry_seed'] == [.1]*6
        return 'complete route'
    monkeypatch.setattr(planner, '_plan_segments_once', solve)
    node = NS(stop_event=threading.Event(), log=lambda *a, **k: None)
    assert planner.plan_segments(node, 'weigh_transfer', candidates=candidates) == 'complete route'
    assert len(calls) == 2 and len(calls[1]['candidates']) == 60


def test_native_batches_continue_after_sixty_without_moving(monkeypatch):
    import graspnet_mtc_pick as planner
    def solve(node, phase, **goals):
        for choice in goals['candidates']:
            if choice['index'] == 64:
                return 64, ['complete route'], {}
        raise RuntimeError('MTC planning failed: no solution in this batch')
    monkeypatch.setattr(planner,'_plan_segments_once',solve)
    result=planner.plan_segments(NS(stop_event=threading.Event()),'transfer',
                                 candidates=[{'index':i} for i in range(65)])
    assert result[0] == 64


def test_candidate_search_keeps_cancel_and_communication_errors(monkeypatch):
    import graspnet_mtc_pick as planner
    stopped=threading.Event(); stopped.set()
    with pytest.raises(InterruptedError,match='canceled'):
        planner.plan_segments(NS(stop_event=stopped),'transfer',candidates=[{'index':0}])
    def disconnected(*a, **kw):
        raise RuntimeError('Native planner disconnected')
    monkeypatch.setattr(planner,'_plan_segments_once',disconnected)
    with pytest.raises(RuntimeError,match='disconnected'):
        planner.plan_segments(NS(stop_event=threading.Event()),'transfer',
                              candidates=[{'index':i} for i in range(65)])


def test_resident_planner_wait_accepts_reply_without_a_global_deadline(tmp_path):
    import os
    from pick_planner_worker import PickPlannerWorker
    reader,writer=os.pipe()
    worker=PickPlannerWorker(tmp_path/'unused.log')
    with os.fdopen(reader,'rb',buffering=0) as stream:
        worker._process=NS(stdout=stream)
        try:
            os.write(writer,b'REBOT_PICK_PLAN {"ok":true}\n')
            assert worker._read_reply(None,lambda:False)=={'ok':True}
            with pytest.raises(InterruptedError,match='canceled'):
                worker._read_reply(None,lambda:True)
        finally:
            os.close(writer)
