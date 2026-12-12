from copy import deepcopy

import pytest

from rebot_tasks.model import from_xml, to_xml
from rebot_tasks.mtc_spec import HELD_RUN_STEPS, decode_spec, encode_spec


def held_spec():
    return dict(grasp_profile='held_home', strategy='fallbacks', branches=[dict(
        id='route', name='파지 후 홈', stages=[dict(id=f's{i}', name=s[0], **(
            dict(action=s[0]) if len(s) == 1 else dict(target=s[0], solver=s[1]))) for i, s in enumerate(HELD_RUN_STEPS)])])


def test_common_transfer_round_trips_both_arms_and_backends():
    for side in ('left', 'right', 'auto'):
        for backend in ('graspnet', 'yolo_foundationpose'):
            task = dict(schema_version=1, id='pickup', name='Pickup', description='', layout={}, root=dict(
                id='transfer', type='MtcTransfer', label='Pickup', children=[], params=dict(
                    arm=side, source='printer_left', destination='held_home', operation='run',
                    vision_backend=backend, mtc=held_spec())))
            assert from_xml(to_xml(task))['root']['params'] == task['root']['params']


def test_edited_stages_remain_planable_but_incomplete_routes_do_not_execute():
    spec = held_spec()
    assert decode_spec(encode_spec(spec, physical=True)) == spec
    edited = deepcopy(spec); edited['branches'][0]['stages'].pop(4)
    assert decode_spec(encode_spec(edited)) == edited
    with pytest.raises(ValueError):
        encode_spec(edited, physical=True)


def test_printer_exit_is_an_executable_endpoint_without_an_intermediate_home():
    spec = held_spec()
    spec['branches'][0]['stages'].pop()
    assert decode_spec(encode_spec(spec, physical=True)) == spec


def test_camera_observation_return_is_editable_and_executable():
    spec = held_spec()
    spec['branches'][0]['stages'][-1].update(target='observation',name='관측 자세 복귀')
    assert decode_spec(encode_spec(spec, physical=True)) == spec
    spec['branches'][0]['stages'].append(dict(id='home',name='HOME',target='home',solver='ompl'))
    assert decode_spec(encode_spec(spec, physical=True)) == spec
