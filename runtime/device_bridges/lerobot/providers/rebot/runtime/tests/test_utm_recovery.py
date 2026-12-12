from copy import deepcopy
import sys
from types import SimpleNamespace

import pytest

from utm_recovery import plan_recovery, recovery_context


def evidence():
    profile = dict(mode='serial', serial_connected=True, serial_calibrated=True, applied=True,
                   contacts={'lower': [0, 0, .085], 'upper': [0, 0, .225]}, layout_revision=12, gap_mm=140.)
    test = dict(experiment_id='test-81', specimen_id='part-3', status='completed', started_at=10., completed_at=20.)
    observation = dict(experiment_id='test-81', specimen_id='part-3', captured_at=25., layout_revision=12,
                       surface='utm_platen')
    return dict(test=test, observation=observation,
                samples=[dict(timestamp=t, utm=deepcopy(profile)) for t in (27., 27.5)],
                now=28., required_clearance_m=.12)


def test_post_test_recovery_correlates_results_observation_and_applied_gap():
    context = recovery_context(**evidence())
    assert context['specimen_id'] == 'part-3'
    assert context['gap_m'] == pytest.approx(.14)
    assert context['layout_revision'] == 12


@pytest.mark.parametrize('failure,match', [
    ('still_running', 'completed'),
    ('old_specimen', 'same specimen'),
    ('prior_capture', 'after the test'),
    ('retained_gap', 'serial feedback'),
    ('different_layout', 'revision changed'),
    ('moving', 'stationary gap'),
    ('insufficient', 'insufficient'),
])
def test_return_gate_rejects_stale_or_inconsistent_evidence(failure, match):
    data = evidence()
    if failure == 'still_running':
        data['test']['status'] = 'running'
    elif failure == 'old_specimen':
        data['observation']['specimen_id'] = 'old'
    elif failure == 'prior_capture':
        data['observation']['captured_at'] = 19.
    elif failure == 'retained_gap':
        data['samples'][1]['utm']['serial_connected'] = False
    elif failure == 'different_layout':
        data['samples'][1]['utm']['layout_revision'] = 13
    elif failure == 'moving':
        data['samples'][1]['utm']['gap_mm'] = 138.
        data['samples'][1]['utm']['contacts']['upper'][2] = .223
    elif failure == 'insufficient':
        data['required_clearance_m'] = .15
    with pytest.raises(ValueError, match=match):
        recovery_context(**data)


def test_recovery_passes_checked_scene_to_full_pick_carry_release_plan(monkeypatch):
    options = evidence()
    part, scene, joints = object(), object(), {'right_joint1': .1}
    node = SimpleNamespace(surface_revision=12, region=SimpleNamespace(
        surface='utm_platen', x=0., y=0., z=.085, size=.148, ceiling=.14))
    destination = SimpleNamespace(surface='table', z=0.)
    candidate = {'index': 2, 'carry': {'position': [.2, 0., .15]}}
    paths = list(range(6))
    arguments = dict(preview_object=part, scene=scene, joints=joints, destination=destination, candidates=[candidate])

    def plan(fixture, phase, **kw):
        assert fixture is node and phase == 'transfer'
        assert kw['source_support'] == {'id': 'qm100t_fixed', 'z': .085}
        assert kw['destination_support'] == {'id': 'table_top', 'z': 0.}
        assert kw['preview_object'] is part and kw['scene_override'] is scene and kw['measured_start'] is joints
        return 2, paths, {'segments': 6}

    monkeypatch.setitem(sys.modules, 'graspnet_mtc_pick', SimpleNamespace(plan_segments=plan))
    context, index, result, report = plan_recovery(node, **options, **arguments)
    assert context['specimen_id'] == 'part-3' and index == 2 and result is paths and report['segments'] == 6
    candidate['carry']['position'][0] = .01
    with pytest.raises(ValueError, match='clear the lower platen'):
        plan_recovery(node, **options, **arguments)
