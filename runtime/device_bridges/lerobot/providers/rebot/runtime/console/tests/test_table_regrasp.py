from copy import deepcopy
import json
from pathlib import Path

import pytest

from rebot_tasks.model import from_xml, to_xml
from rebot_tasks.mtc_spec import TABLE_REGRASP_STEPS, validate_spec
from rebot_tasks.table_regrasp_examples import table_regrasp_task


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('axis', ['x', 'y'])
def test_table_tasks_retain_source_and_transit_order(side, axis):
    path = Path(__file__).parents[1] / 'examples' / f'printer-scale-utm-{side}.json'
    source = json.loads(path.read_text())
    original = deepcopy(source)
    task = table_regrasp_task(source, axis)
    assert source == original
    assert task['id'] == f'printer-scale-table-{axis}-utm-{side}'
    assert task['name'] == task['root']['label'] == f'Printer → Scale → Table → UTM · {axis.upper()} · {side.title()}'
    nodes = from_xml(to_xml(task))['root']['children']
    assert len(nodes) == 3 and nodes[1]['params']['vision_backend'] == 'graspnet'
    spec = nodes[-1]['params']['mtc']
    assert spec == task['root']['children'][-1]['params']['mtc']
    validate_spec(spec, physical=True)
    assert spec['table_regrasp']['axis'] == axis
    branch = spec['branches'][0]
    names = [step.get('action') or step.get('operation') or step.get('target') for step in branch['stages']]
    i = names.index('table_carry')
    assert names[i-2:i] == ['base_transit', 'home_transit']
    assert names[i:i+12] == [step[0] for step in TABLE_REGRASP_STEPS]
    assert names[i+12:] == ['table_home_transit', 'carry', 'hover', 'place', 'open', 'detach', 'retreat', 'home']
    assert names.count('read_weight') == 1
    assert len(branch['stages']) == 36
    via = branch['stages'].pop(i+12)
    assert via['solver'] == 'ompl' and 'offset_m' not in via
    validate_spec(spec, physical=True)  # Previously saved direct table exits.
    branch['stages'].insert(i+11, via)
    with pytest.raises(ValueError):
        validate_spec(spec, physical=True)
    branch['stages'].insert(i+12, branch['stages'].pop(i+11))
    branch['stages'].pop(names.index('table_attach'))
    with pytest.raises(ValueError):
        validate_spec(spec, physical=True)
