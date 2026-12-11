"""Allowlisted native MTC stages and their editor connections."""
import base64
import binascii
import json
import math
import re

from .mtc_spec import MAX_SPEC_PORT, PORT, _entry

STAGES = {
    'FixedState': {'state'},
    'CurrentState': set(),
    'MoveTo': {'pose', 'solver'},
    'MoveRelative': {'frame', 'axis', 'distance_m'},
    'Connect': {'solver'},
    'GeneratePose': {'frame', 'xyz_m', 'quaternion_xyzw', 'monitor'},
    'GenerateGraspPose': {'object', 'eef', 'pregrasp', 'grasp', 'angle_delta', 'monitor'},
    'GeneratePlacePose': {'object', 'frame', 'xyz_m', 'quaternion_xyzw', 'monitor'},
    'ComputeIK': {'group', 'eef', 'ik_frame', 'max_solutions', 'min_solution_distance', 'timeout'},
    'ModifyPlanningScene': {'operation', 'object', 'link', 'links'},
    'SerialContainer': set(), 'Alternatives': set(), 'Fallbacks': set(), 'Merger': set(),
}
POSE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,159}')
FIELDS = {'group', 'nodes', 'edges'}
CONTAINERS = {'SerialContainer', 'Alternatives', 'Fallbacks', 'Merger', 'ComputeIK'}
PARALLEL = {'Alternatives', 'Fallbacks', 'Merger'}
GENERATORS = {'GeneratePose', 'GenerateGraspPose', 'GeneratePlacePose'}
GROUPS = ('left_arm', 'right_arm', 'both_arms', 'left_gripper', 'right_gripper')
LEGACY = {'FixedState', 'MoveTo', 'MoveRelative', 'Connect'}
FRAME = re.compile(r'[A-Za-z0-9_/][A-Za-z0-9_./-]{0,159}')
VISION_BACKENDS = ('graspnet', 'yolo_obb', 'yolo_foundationpose')
VISION_MOVE_TO = {'backend', 'target', 'solver'}
SCENE_MOVE_TO = {'object', 'xyz_m', 'quaternion_xyzw', 'solver', 'keepouts'}


def _finite(value):
    if type(value) not in (float, int):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _metric_vector(value, *, size=False):
    return (isinstance(value, list) and len(value) == 3
            and all(_finite(x) and abs(x) <= 10 and (not size or x > 0) for x in value))


def _scene_object(value):
    return isinstance(value, str) and POSE.fullmatch(value) is not None


def _validate_scene_goal(params):
    if not _scene_object(params['object']) or not _metric_vector(params['xyz_m']) or params['solver'] != 'ompl':
        raise ValueError('Scene MoveTo requires a collision object, an XYZ offset within 10 m, and OMPL.')
    rotation = params['quaternion_xyzw']
    if (not isinstance(rotation, list) or len(rotation) != 4 or not all(_finite(x) and abs(x) <= 1.00001 for x in rotation)
            or abs(sum(x*x for x in rotation) - 1.) > 1e-5):
        raise ValueError('Enter a unit quaternion in XYZW order.')
    boxes = params['keepouts']
    if not isinstance(boxes, list) or len(boxes) > 16:
        raise ValueError('Use up to 16 keepout boxes.')
    for box in boxes:
        if (not isinstance(box, dict) or set(box) != {'object', 'xyz_m', 'size_m'} or not _scene_object(box['object'])
                or not _metric_vector(box['xyz_m']) or not _metric_vector(box['size_m'], size=True)):
            raise ValueError('A keepout box needs a collision object, XYZ offset and positive dimensions within 10 m.')


def _name(value, key, complete, *, frame=False):
    if value == '' and not complete:
        return
    pattern = FRAME if frame else POSE
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f'Enter a valid MTC {key}.')


def _pose(params, complete):
    _name(params['frame'], 'frame', complete, frame=True)
    q = params['quaternion_xyzw']
    if (not _metric_vector(params['xyz_m']) or not isinstance(q, list) or len(q) != 4
            or not all(_finite(x) for x in q) or abs(sum(x*x for x in q) - 1.) > 1e-5):
        raise ValueError('Enter an XYZ offset within 10 m and unit quaternion in XYZW order.')


def _parameters(node, complete, backends):
    kind, params = node['type'], node['params']
    if kind not in STAGES or not isinstance(params, dict):
        raise ValueError('Invalid native MTC stage or parameters.')
    if kind in ('MoveTo', 'MoveRelative', 'Connect') and 'group' in params:
        if params['group'] not in GROUPS:
            raise ValueError('Select a valid MTC motion group.')
        params = {key: value for key, value in params.items() if key != 'group'}
    if kind == 'MoveTo' and set(params) == SCENE_MOVE_TO:
        _validate_scene_goal(params)
        return
    if kind == 'MoveTo' and set(params) == VISION_MOVE_TO:
        if (params['backend'] not in VISION_BACKENDS or params['target'] not in ('pregrasp', 'grasp')
                or params['solver'] not in ('ompl', 'cartesian')):
            raise ValueError('Select a vision backend, a detected pose and OMPL or Cartesian planning.')
        backends.add(params['backend'])
        return
    if set(params) != STAGES[kind]:
        raise ValueError('Invalid native MTC stage or parameters.')
    if kind in ('FixedState', 'MoveTo'):
        pose = params['state' if kind == 'FixedState' else 'pose']
        if not isinstance(pose, str) or not POSE.fullmatch(pose):
            raise ValueError('Enter a valid SRDF pose name.')
    if kind in ('MoveTo', 'Connect') and params['solver'] not in ('joint', 'ompl'):
        raise ValueError('Select a joint interpolation or OMPL solver.')
    if kind == 'MoveRelative':
        distance = params['distance_m']
        if (params['frame'] not in ('world', 'tool') or params['axis'] not in ('x', 'y', 'z')
                or not _finite(distance) or not 0 < abs(distance) <= 10):
            raise ValueError('MoveRelative needs a coordinate frame, axis and nonzero distance within 10 m.')
    if kind in GENERATORS:
        _name(params['monitor'], 'monitored stage ID', complete)
    if kind in ('GeneratePose', 'GeneratePlacePose'):
        _pose(params, complete)
    if kind in ('GenerateGraspPose', 'GeneratePlacePose', 'ModifyPlanningScene'):
        _name(params['object'], 'object', complete)
    if kind == 'GenerateGraspPose':
        for key in ('eef', 'pregrasp', 'grasp'):
            _name(params[key], key, complete)
        delta = params['angle_delta']
        if not _finite(delta) or not 0 < delta <= 2*math.pi:
            raise ValueError('Grasp angle delta must be greater than zero and at most 2π.')
    if kind == 'ComputeIK':
        if params['group'] not in GROUPS[:3]:
            raise ValueError('Select an arm group for ComputeIK.')
        for key in ('eef', 'ik_frame'):
            _name(params[key], key, complete)
        count, distance, timeout = (params[key] for key in ('max_solutions', 'min_solution_distance', 'timeout'))
        if (not _finite(count) or int(count) != count or not 1 <= count <= 100
                or not _finite(distance) or not 0 <= distance <= 10
                or not _finite(timeout) or not 0 < timeout <= 30):
            raise ValueError('ComputeIK needs 1–100 solutions, distance 0–10 and timeout greater than zero up to 30 seconds.')
    if kind == 'ModifyPlanningScene':
        op = params['operation']
        if op not in ('attach', 'detach', 'allow_collision', 'forbid_collision'):
            raise ValueError('Choose an attachment or collision operation.')
        _name(params['link'], 'attachment link', complete and op in ('attach', 'detach'))
        links = params['links']
        if not isinstance(links, list) or len(links) > 100:
            raise ValueError('Collision links must be a list of up to 100 link names.')
        for link in links:
            _name(link, 'collision link', True)
        if complete and op in ('allow_collision', 'forbid_collision') and not links:
            raise ValueError('Select collision links for the scene operation.')


def _ordered(nodes, edges, complete, mode):
    local = {node['id']: node for node in nodes}
    successor, incoming = {}, set()
    for edge in edges:
        if not isinstance(edge, dict) or set(edge) != {'from', 'to'}:
            raise ValueError('Each MTC connection needs a source and destination stage.')
        source, target = edge['from'], edge['to']
        if not all(isinstance(key, str) and key in local for key in (source, target)):
            raise ValueError('MTC connections must refer to stages in the same container.')
        if source in successor or target in incoming:
            raise ValueError('Each MTC stage can have one input and one output connection.')
        successor[source] = target
        incoming.add(target)
    starts = [node['id'] for node in nodes if node['id'] not in incoming]
    ordered = []
    for start in starts:
        ident = start
        while ident is not None:
            ordered.append(local[ident])
            ident = successor.get(ident)
    if len(ordered) != len(nodes):
        raise ValueError('MTC connections cannot form a cycle.')
    if mode in PARALLEL or mode == 'ComputeIK':
        if edges:
            raise ValueError('Parallel branches and ComputeIK children have no inter-branch edges.')
        if mode == 'ComputeIK' and (len(nodes) > 1 or complete and len(nodes) != 1):
            raise ValueError('ComputeIK requires exactly one pose generator.')
        if mode == 'ComputeIK' and nodes and nodes[0]['type'] not in GENERATORS:
            raise ValueError('ComputeIK requires a pose generator child.')
        if complete and not nodes:
            raise ValueError('Add at least one branch to the MTC container.')
        return nodes
    if complete and len(starts) != 1:
        raise ValueError('Connect the MTC stages into a single path before planning.')
    if complete and mode == 'root' and all(node['type'] in LEGACY for node in ordered):
        boundary = [node['type'] for node in ordered if node['type'] in ('FixedState', 'Connect')]
        if not boundary or len(boundary) % 2 != 1 or any(
                kind != ('Connect' if index % 2 else 'FixedState') for index, kind in enumerate(boundary)):
            raise ValueError('Add a FixedState, and put one Connect between each pair of FixedState stages.')
    return ordered


def validate_graph(graph, *, require_path=False, physical=False):
    ids, backends, constructed = set(), set(), set()

    def level(value, depth, mode='root'):
        fields = FIELDS if mode == 'root' else {'nodes', 'edges'}
        if not isinstance(value, dict) or not fields <= set(value) <= fields | {'layout'}:
            raise ValueError('An MTC task requires an arm, stages and connections.')
        if depth > 8:
            raise ValueError('MTC containers can be nested up to 8 levels.')
        if mode == 'root' and value['group'] not in GROUPS[:3]:
            raise ValueError('Select a valid MTC arm group.')
        nodes, edges = value['nodes'], value['edges']
        if not isinstance(nodes, list) or not isinstance(edges, list) or len(edges) > len(nodes):
            raise ValueError('An MTC task requires stage and connection lists.')
        for node in nodes:
            kind = node.get('type') if isinstance(node, dict) else None
            if not isinstance(kind, str) or kind not in STAGES:
                raise ValueError('Invalid native MTC stage or parameters.')
            keys = {'id', 'name', 'type', 'params'}
            if kind in CONTAINERS:
                keys.add('children')
            _entry(node, keys, ids)
            if len(ids) > 48:
                raise ValueError('An MTC task can contain up to 48 stages.')
            _parameters(node, require_path, backends)
        ordered = _ordered(nodes, edges, require_path, mode)
        for node in ordered:
            if node['type'] in CONTAINERS:
                level(node['children'], depth+1, node['type'])
            if node['type'] in GENERATORS and require_path and node['params']['monitor'] not in constructed:
                raise ValueError('The monitored stage must exist earlier in the MTC construction order.')
            constructed.add(node['id'])
        layout = value.get('layout', {})
        if not isinstance(layout, dict) or set(layout) - {node['id'] for node in nodes}:
            raise ValueError('MTC layout refers to an unknown stage.')
        for point in layout.values():
            if (not isinstance(point, dict) or set(point) != {'x', 'y'}
                    or any(not _finite(v) or abs(v) > 1_000_000 for v in point.values())):
                raise ValueError('Invalid MTC stage position.')
        return ordered

    path = level(graph, 1)
    if require_path and len(backends) > 1:
        raise ValueError('Use one vision backend per MTC task.')
    if require_path and physical:
        first = path[0]
        while first['type'] == 'SerialContainer':
            first = _ordered(first['children']['nodes'], first['children']['edges'], True, 'SerialContainer')[0]
        if first['type'] != 'CurrentState' and (
                first['type'] != 'FixedState' or first['params']['state'] != 'current'):
            raise ValueError('An MTC run must start with CurrentState or a FixedState using current state.')
    return graph


def _wire_graph(graph):
    result = {key: graph[key] for key in ('group', 'edges') if key in graph}
    result['nodes'] = [
        {**node, 'children': _wire_graph(node['children'])} if 'children' in node else node
        for node in graph['nodes']
    ]
    return result


def _editor_graph(graph):
    result = {**graph, 'layout': {}}
    result['nodes'] = [
        {**node, 'children': _editor_graph(node['children'])} if 'children' in node else node
        for node in graph['nodes']
    ]
    return result


def encode_graph(graph, *, require_path=False, physical=False):
    validate_graph(graph, require_path=require_path, physical=physical)
    payload = json.dumps(_wire_graph(graph),
                         ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip('=')
    if len(encoded) > MAX_SPEC_PORT:
        raise ValueError('MTC task is too large. Shorten its stage names.')
    return encoded


def decode_graph(wire):
    if not isinstance(wire, str) or not 1 <= len(wire) <= MAX_SPEC_PORT or not PORT.fullmatch(wire):
        raise ValueError('Invalid native MTC task encoding.')
    try:
        payload = base64.b64decode(wire + '=' * (-len(wire) % 4), altchars=b'-_', validate=True)
        graph = json.loads(payload.decode())
    except (binascii.Error, ValueError, RecursionError) as exc:
        raise ValueError('Invalid native MTC task encoding.') from exc
    if not isinstance(graph, dict) or set(graph) != FIELDS:
        raise ValueError('Invalid native MTC task fields.')
    return _editor_graph(validate_graph(graph))
