"""Read the native MoveIt Task Constructor transfer graph for the console."""
from functools import lru_cache
import json
import math
import subprocess

from .connector import ConnectorUnavailable
from .model import valid_id
from .mtc_spec import validate_spec

SCHEMA = 'rebot.mtc.transfer-graph.v1'
PLANNER = '/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/graspnet_pick_plan'


def validate_graph(graph):
    if not isinstance(graph, dict) or graph.get('schema') != SCHEMA:
        raise ValueError('Invalid MTC graph schema.')
    stages = graph.get('stages')
    if not isinstance(stages, list) or not 1 <= len(stages) <= 64:
        raise ValueError('Invalid MTC graph stage count.')
    ids = set()
    result = {'schema': SCHEMA, 'stages': []}
    for stage in stages:
        identifier = valid_id(stage['id'])
        name, kind, parent = stage['name'], stage['type'], stage['parent']
        valid_id(kind)
        if identifier in ids or not isinstance(name, str) or not 1 <= len(name) <= 160:
            raise ValueError('Invalid MTC graph stage.')
        if (not ids and (kind != 'Task' or parent is not None)
                or ids and (kind == 'Task' or parent not in ids)):
            raise ValueError('Invalid MTC graph hierarchy.')
        ids.add(identifier)
        data = {'id': identifier, 'name': name, 'type': kind, 'parent': parent}
        for key in ('solver', 'phase'):
            value = stage.get(key)
            if isinstance(value, str) and 0 < len(value) <= 80:
                data[key] = value
        if kind == 'ReadMeasurement':
            timeout = stage.get('timeout_s')
            if (stage.get('operation') != 'read_weight' or stage.get('execution') != 'external'
                    or type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 120):
                raise ValueError('Invalid MTC measurement stage.')
            data.update(operation='read_weight', timeout_s=timeout, execution='external')
        if type(stage.get('solved')) is bool:
            data['solved'] = stage['solved']
        for key in ('native_id', 'waypoints'):
            value = stage.get(key)
            if type(value) is int and 0 <= value < 2**53:
                data[key] = value
        for key in ('duration_s', 'cost'):
            value = stage.get(key)
            if type(value) in (int, float) and -math.inf < value < math.inf:
                data[key] = value
        result['stages'].append(data)
    if graph.get('arm') in ('left', 'right'):
        result['arm'] = graph['arm']
    if type(graph.get('candidate')) is int and 0 <= graph['candidate'] < 2**53:
        result['candidate'] = graph['candidate']
    return result


@lru_cache(maxsize=1)
def load_transfer_graph():
    try:
        description = subprocess.run([PLANNER, '--describe-transfer'], check=True,
                                     capture_output=True, text=True, timeout=3)
        graph = json.loads(description.stdout)
        definition = validate_graph(graph)
        if 'editable' in graph:
            definition['editable'] = validate_spec(graph['editable'])
        return definition
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        raise ConnectorUnavailable('Native MTC transfer graph is unavailable.') from exc
