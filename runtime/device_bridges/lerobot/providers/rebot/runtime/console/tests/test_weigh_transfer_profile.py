from copy import deepcopy

import pytest

from rebot_tasks.model import from_xml, to_xml
from rebot_tasks.mtc_spec import decode_spec, encode_spec
from rebot_tasks.mtc_graph import validate_graph


def weigh_spec():
    steps = [('scale_carry', 'seeded_ompl'), ('scale_hover', 'cartesian'), ('scale_place', 'cartesian'),
             ('scale_open', 'joint'), ('scale_detach',), ('scale_retreat', 'cartesian'),
             ('read_weight', 'external'), ('scale_allow_contact',), ('scale_regrasp', 'cartesian'),
             ('scale_close', 'joint'), ('scale_attach',), ('scale_lift', 'cartesian'),
             ('restore_scale_collision',), ('carry', 'seeded_ompl'), ('hover', 'cartesian'),
             ('place', 'cartesian'), ('open', 'joint'), ('detach',), ('retreat', 'cartesian'), ('home', 'ompl')]
    stages = [dict(id=f's{i}', name=step[0], **(
        dict(operation='read_weight', timeout_s=12) if step[0] == 'read_weight' else
        dict(action=step[0]) if len(step) == 1 else dict(target=step[0], solver=step[1])))
        for i, step in enumerate(steps)]
    return dict(grasp_profile='weigh_transfer', strategy='fallbacks',
                branches=[dict(id='route', name='계량 후 UTM', stages=stages)])


def document(arm='left', source='held', destination='utm_platen'):
    return dict(schema_version=1, id='weigh', name='Weigh', description='', layout={}, root=dict(
        id='transfer', type='MtcTransfer', label='Weigh transfer', children=[], params=dict(
            arm=arm, source=source, destination=destination, operation='run', mtc=weigh_spec())))


def test_weigh_transfer_roundtrips_explicit_arms_and_measurement_boundary():
    for arm in ('left', 'right'):
        task = document(arm)
        assert from_xml(to_xml(task))['root']['params'] == task['root']['params']
    spec = weigh_spec()
    assert decode_spec(encode_spec(spec, physical=True)) == spec


@pytest.mark.parametrize('arm,source,destination', [('auto', 'held', 'utm_platen'),
    ('left', 'table', 'utm_platen'), ('right', 'held', 'scale_pan')])
def test_weigh_transfer_cannot_silently_change_arm_or_route(arm, source, destination):
    with pytest.raises(ValueError):
        to_xml(document(arm, source, destination))


def test_measurement_requires_bounded_timeout_and_order_before_regrasp():
    spec = weigh_spec()
    for timeout in (0, -1, 121, True, float('nan')):
        invalid = deepcopy(spec)
        invalid['branches'][0]['stages'][6]['timeout_s'] = timeout
        with pytest.raises(ValueError):
            encode_spec(invalid)
    spec['branches'][0]['stages'][6]['timeout_s'] = 8
    assert decode_spec(encode_spec(spec, physical=True)) == spec
    spec['branches'][0]['stages'].pop(6)
    assert decode_spec(encode_spec(spec)) == spec
    with pytest.raises(ValueError):
        encode_spec(spec, physical=True)


def test_measurement_graph_preserves_external_operation_without_claiming_read():
    graph = dict(schema='rebot.mtc.transfer-graph.v1', stages=[
        dict(id='task', name='Task', type='Task', parent=None),
        dict(id='weigh', name='Weight', type='ReadMeasurement', parent='task',
             operation='read_weight', timeout_s=12, execution='external', solved=True)])
    assert validate_graph(graph) == graph


def test_optional_transit_waypoints_preserve_existing_release_sequence():
    spec = weigh_spec()
    stages = spec['branches'][0]['stages']
    for target, before in [('scale_front', 'scale_carry'), ('base_transit', 'carry')]:
        index = next(i for i,s in enumerate(stages) if s.get('target') == before)
        stages.insert(index, dict(id=target,name=target,target=target,solver='seeded_ompl',offset_m=[-.15,0.,0.]))
    assert decode_spec(encode_spec(spec, physical=True)) == spec
    bad = deepcopy(spec)
    bad['branches'][0]['stages'][0]['offset_m'] = [float('nan'),0,0]
    with pytest.raises(ValueError): encode_spec(bad)
    bad = deepcopy(spec)
    waypoint = bad['branches'][0]['stages'].pop(0)
    bad['branches'][0]['stages'].append(waypoint)
    with pytest.raises(ValueError): encode_spec(bad, physical=True)


def test_home_transit_is_an_editable_named_joint_goal_before_utm_carry():
    spec=weigh_spec();stages=spec['branches'][0]['stages']
    index=next(i for i,s in enumerate(stages) if s.get('target')=='carry')
    stages.insert(index,dict(id='home-transit',name='HOME 통과',target='home_transit',solver='ompl'))
    assert decode_spec(encode_spec(spec,physical=True))==spec
    task=document();task['root']['params']['mtc']=spec
    assert from_xml(to_xml(task))['root']['params']==task['root']['params']


@pytest.mark.parametrize('solver', ['cartesian', 'seeded_ompl'])
def test_retract_then_home_then_carry_roundtrips_as_one_authored_route(solver):
    spec=weigh_spec();stages=spec['branches'][0]['stages']
    i=next(i for i,s in enumerate(stages) if s.get('target')=='carry')
    stages[i:i]=[
        dict(id='scale-exit',name='Straight retract',target='base_transit',solver=solver,offset_m=[-.15,0.,0.]),
        dict(id='home-pass',name='HOME transit',target='home_transit',solver='ompl')]
    assert decode_spec(encode_spec(spec,physical=True))==spec
    task=document();task['root']['params']['mtc']=spec
    assert from_xml(to_xml(task))['root']['params']==task['root']['params']
    # A waypoint chain must finish at carry, not cross release/regrasp.
    bad=deepcopy(spec);bad['branches'][0]['stages'].pop(i+2)
    with pytest.raises(ValueError):encode_spec(bad,physical=True)


def test_authored_utm_retreat_offset_roundtrips_without_moving_place_goal():
    task=document();before=deepcopy(task);spec=task['root']['params']['mtc']
    retreat=next(s for s in spec['branches'][0]['stages'] if s.get('target')=='retreat')
    retreat['offset_m']=[.25,0.,0.]
    assert decode_spec(encode_spec(spec,physical=True))==spec
    assert from_xml(to_xml(task))['root']['params']==task['root']['params']
    retreat.pop('offset_m')
    assert task==before


@pytest.mark.parametrize('offset', [[float('nan'),0,0], [True,0,0], [0,0], [1.1,0,0]])
def test_utm_retreat_rejects_malformed_offsets(offset):
    spec=weigh_spec()
    next(s for s in spec['branches'][0]['stages'] if s.get('target')=='retreat')['offset_m']=offset
    with pytest.raises(ValueError):encode_spec(spec,physical=True)
