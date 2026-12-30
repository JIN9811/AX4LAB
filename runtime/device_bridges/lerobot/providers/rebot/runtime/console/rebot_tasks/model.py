"""Small, allowlisted behavior-tree document format; no executable user scripts."""
import copy
import json
import math
import re
import xml.etree.ElementTree as ET

from .mtc_spec import FACE_GRASP_PROFILE, HELD_PLACE_PROFILE, WEIGH_TRANSFER_PROFILE, decode_spec, encode_spec
from .mtc_task import decode_graph, encode_graph
from .contact import (CONTACT_TYPES, DEFAULTS as CONTACT_DEFAULTS, OPTIONAL as CONTACT_OPTIONAL, RATE_KEYS, encode_contact,
                      decode_contact, validate_contact, match_overlap)

ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
GROUPS = ['left_arm', 'right_arm', 'both_arms']
ARMS = ['left', 'right']
MTC_TRANSFER_ZONES = ('table', 'utm_platen', 'scale_pan', 'printer_left', 'printer_right')
MTC_PRINTERS = ('printer_left', 'printer_right')
MTC_HELD_SOURCES = (*MTC_PRINTERS, 'utm_platen')
MTC_PRINTER_VISION_BACKENDS = ('graspnet', 'yolo_foundationpose')
MTC_HELD_HOME = 'held_home'
MAX_EXECUTION_REVISION = (1 << 63) - 1
CATALOG = [
    *[dict(type=k,label=k,category='action',defaults=v) for k,v in CONTACT_DEFAULTS.items()],
    {'type': 'Sequence', 'label': '순서 실행', 'category': 'control', 'defaults': {}},
    {'type': 'Fallback', 'label': '대안 실행', 'category': 'control', 'defaults': {}},
    {'type': 'Repeat', 'label': '반복', 'category': 'decorator', 'defaults': {'mode': 'count', 'count': 2, 'duration_s': 600}},
    {'type': 'Retry', 'label': '실패 시 재시도', 'category': 'decorator', 'defaults': {'attempts': 2}},
    {'type': 'MoveTo', 'label': '저장 자세로 이동', 'category': 'action', 'defaults': {'group': 'both_arms', 'state': '', 'velocity': 0.3, 'acceleration': 0.3, 'gripper_mode': 'preserve'}},
    {'type': 'GraspModel', 'label': '파지 모델 관리', 'category': 'action', 'defaults': {'operation': 'load'}},
    {'type': 'VLA', 'label': 'VLA', 'category': 'action',
     'defaults': {'operation': 'load', 'target': 'local', 'model': '', 'task_instruction': '', 'duration_s': 30}},
    {'type': 'GraspDetect', 'label': '파지 후보 검출', 'category': 'action', 'defaults': {'group': 'left_arm'}},
    {'type': 'MtcMerge', 'label': '양팔 경로 병합 계획', 'category': 'action', 'defaults': {'left_state': '', 'right_state': '', 'velocity': 0.1, 'acceleration': 0.1}},
    {'type': 'MtcTransfer', 'label': 'MTC 시편 이송', 'category': 'action', 'defaults': {'arm': 'auto', 'source': 'table', 'destination': 'utm_platen', 'operation': 'plan'}},
    {'type': 'MtcTask', 'label': 'MTC 작업', 'category': 'action', 'defaults': {'operation': 'plan', 'velocity': 0.1, 'acceleration': 0.1, 'mtc_task': {'group': 'right_arm', 'nodes': [], 'edges': [], 'layout': {}}}},
    {'type': 'GraspCandidate', 'label': '파지 후보에 접근', 'category': 'action', 'defaults': {'group': 'left_arm', 'mode': 'plan', 'strategy': 'selected', 'velocity': 0.1, 'acceleration': 0.1}},
    {'type': 'ReplayTrajectory', 'label': '녹화 경로 재생', 'category': 'action', 'defaults': {'trajectory': '', 'speed': 1.0}},
    {'type': 'Gripper', 'label': '집게 여닫기', 'category': 'action', 'defaults': {'arm': 'left', 'command': 'open'}},
    {'type': 'CallTask', 'label': 'Call Task', 'category': 'action', 'defaults': {'task_id': ''}},
    {'type': 'Wait', 'label': '대기', 'category': 'action', 'defaults': {'seconds': 1}},
]
DEFAULTS = {n['type']: n['defaults'] for n in CATALOG}
# Older task revisions can still be read and round-tripped.
DEFAULTS['MtcPrinterPick'] = {'arm': 'right', 'printer': 'printer_right', 'operation': 'plan', 'vision_backend': 'graspnet'}

class InvalidTask(ValueError):
    def __init__(self, message, node_id=None):
        super().__init__(message)
        self.errors = [{'node_id': node_id, 'message': message}]


def valid_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise InvalidTask('ID must contain 1–64 letters, digits, underscores or hyphens.')
    return value


def _text(value, limit, name, allow_empty=False):
    if not isinstance(value, str) or len(value) > limit or (not allow_empty and not value.strip()) or any(ord(c) < 32 and c not in '\n\t' for c in value):
        raise InvalidTask(f'Invalid {name}.')


def _number(value, low, high, name, integer=False, exclusive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value > high or (value <= low if exclusive else value < low) or (integer and not isinstance(value, int)):
        raise InvalidTask(f'{name} must be {"an integer " if integer else ""}between {low} and {high}.')


def validate_vla(params):
    if not isinstance(params, dict) or params.keys() != DEFAULTS['VLA'].keys():
        raise InvalidTask('Invalid VLA fields.')
    op = params['operation']
    if op not in ('load', 'play', 'load_play', 'unload'):
        raise InvalidTask('Invalid VLA operation.')
    valid_id(params['target'])
    _text(params['model'], 1024, 'model', True)
    if op in ('load', 'load_play') and params['target'] == 'local' and not params['model'].strip():
        raise InvalidTask('Choose a VLA checkpoint.')
    _text(params['task_instruction'], 2000, 'Task Instruction', op not in ('play', 'load_play'))
    _number(params['duration_s'], 0, 86400, 'duration_s')


def validate(task):
    if not isinstance(task, dict) or set(task) - {'schema_version', 'id', 'name', 'description', 'root', 'layout'}:
        raise InvalidTask('Unknown task fields.')
    if task.get('schema_version') != 1 or isinstance(task.get('schema_version'), bool):
        raise InvalidTask('schema_version must be 1.')
    valid_id(task.get('id')); _text(task.get('name'), 160, 'name')
    _text(task.get('description', ''), 4000, 'description', True)
    ids = set()
    def visit(node, depth):
        if depth > 24 or len(ids) >= 256:
            raise InvalidTask('A task is limited to 256 nodes and 24 levels.')
        if not isinstance(node, dict) or set(node) != {'id', 'type', 'label', 'params', 'children'}:
            raise InvalidTask('Every node needs id, type, label, params and children.')
        nid = valid_id(node['id'])
        if nid in ids: raise InvalidTask('Duplicate node ID.', nid)
        ids.add(nid); _text(node['label'], 160, 'node label', True)
        kind, params, children = node['type'], node['params'], node['children']
        if kind not in DEFAULTS: raise InvalidTask('Unsupported node type.', nid)
        allowed = set(DEFAULTS[kind])
        required = allowed.copy()
        if kind == 'MoveTo':
            allowed.add('payload')
            required.discard('gripper_mode')
        elif kind in CONTACT_TYPES:
            allowed.update(CONTACT_OPTIONAL[kind])
            # validate_contact enforces exactly one speed mode.
            required.difference_update(RATE_KEYS)
        elif kind == 'GraspCandidate':
            required.difference_update(('mode', 'strategy'))
        elif kind == 'MtcTransfer':
            allowed.update(('mtc', 'vision_backend', 'through_home_to'))
        elif kind == 'MtcPrinterPick':
            required.discard('vision_backend')
        elif kind == 'MtcTask':
            required.difference_update(('operation', 'velocity', 'acceleration'))
        if not isinstance(params, dict) or not required <= set(params) <= allowed: raise InvalidTask('Invalid node parameters.', nid)
        if not isinstance(children, list): raise InvalidTask('children must be an ordered list.', nid)
        if kind in ('Sequence', 'Fallback'):
            if not children: raise InvalidTask('Control nodes require at least one child.', nid)
        elif kind in ('Repeat', 'Retry'):
            if len(children) != 1: raise InvalidTask('Decorator nodes require exactly one child.', nid)
        elif children: raise InvalidTask('Action nodes cannot have children.', nid)
        try:
            if kind in CONTACT_TYPES:
                validate_contact(kind, params)
            elif kind == 'Repeat':
                if params['mode'] not in ('count', 'duration'): raise InvalidTask('Invalid repeat mode.')
                _number(params['count'], 1, 10000, 'count', True)
                _number(params['duration_s'], .1, 86400, 'duration_s')
            elif kind == 'Retry': _number(params['attempts'], 1, 100, 'attempts', True)
            elif kind == 'CallTask':
                if not params['task_id']:
                    raise InvalidTask('Choose a saved task to call.')
                if valid_id(params['task_id']) == task['id']:
                    raise InvalidTask('A task cannot call itself.')
            elif kind == 'VLA': validate_vla(params)
            elif kind == 'Wait': _number(params['seconds'], 0, 3600, 'seconds')
            elif kind == 'GraspModel':
                if params['operation'] not in ('load', 'unload'):
                    raise InvalidTask('Grasp model operation must be load or unload.')
            elif kind in ('GraspDetect', 'GraspCandidate'):
                if params['group'] not in ('left_arm', 'right_arm'):
                    raise InvalidTask('Select a single arm for grasp detection or approach.')
                if kind == 'GraspCandidate' and params.get('mode', 'plan') not in ('plan', 'execute'):
                    raise InvalidTask('Grasp candidate mode must be plan or execute.')
                if kind == 'GraspCandidate' and params.get('strategy', 'selected') not in ('selected', 'fallbacks', 'alternatives'):
                    raise InvalidTask('Invalid grasp candidate strategy.')
            elif kind == 'MtcTransfer':
                arm, source, destination = params['arm'], params['source'], params['destination']
                if isinstance(params.get('mtc'), dict) and 'during_grasp' in params['mtc']:
                    match_overlap(params,params['mtc']['during_grasp'])
                if (isinstance(params.get('mtc'), dict) and 'start_from_home' in params['mtc']
                        and (source not in MTC_PRINTERS or destination != MTC_HELD_HOME)):
                    raise InvalidTask('Start from HOME is available for printer pickup only.')
                if source not in (*MTC_TRANSFER_ZONES, 'held') or destination not in (*MTC_TRANSFER_ZONES, MTC_HELD_HOME):
                    raise InvalidTask('Invalid specimen transfer zone.')
                if source == destination:
                    raise InvalidTask('Choose different source and destination zones.')
                if arm not in ('left', 'right', 'auto'):
                    raise InvalidTask('Invalid specimen transfer arm.')
                if arm == 'auto' and 'table' not in (source, destination) and destination != MTC_HELD_HOME:
                    raise InvalidTask('Automatic arm assignment requires the table as a source or destination.')
                if params['operation'] not in ('plan', 'run'):
                    raise InvalidTask('Specimen transfer operation must be plan or run.')
                weigh_transfer = params.get('mtc', {}).get('grasp_profile') == WEIGH_TRANSFER_PROFILE
                if params.get('mtc', {}).get('grasp_profile') == HELD_PLACE_PROFILE:
                    if source != 'held' or arm not in ARMS or destination != 'printer_' + arm:
                        raise InvalidTask('Bed placement requires a held specimen and the selected arm’s printer.')
                elif source == 'held' or weigh_transfer:
                    if not (weigh_transfer and source == 'held' and destination == 'utm_platen'
                            and arm in ('left', 'right')):
                        raise InvalidTask('Weigh transfer requires held → UTM with an explicit arm.')
                if 'through_home_to' in params:
                    state = params['through_home_to']
                    _text(state, 160, 'through_home_to')
                    if (source != 'utm_platen' or destination != MTC_HELD_HOME or len(state.encode()) > 160
                            or any(c in state for c in '{}\n\r\t')):
                        raise InvalidTask('Select a saved arm pose after the UTM pickup HOME waypoint.')
                    encode_spec(params.get('mtc'), physical=True)
                    if any(tuple(s.get('target') or s.get('action') for s in branch['stages']) !=
                           ('pregrasp','grasp','close','attach','lift','restore_source_collision','exit','home')
                           for branch in params['mtc']['branches']):
                        raise InvalidTask('A continuous pickup needs a withdrawal ending in HOME.')
                if destination == MTC_HELD_HOME:
                    if source not in MTC_HELD_SOURCES or params.get('mtc', {}).get('grasp_profile') != 'held_home':
                        raise InvalidTask('Held home requires a printer or UTM source and the held-home stage definition.')
                    if source == 'utm_platen' and (arm not in ARMS or params.get('vision_backend', 'graspnet') != 'graspnet'):
                        raise InvalidTask('UTM pickup uses GraspNet and the arm of the observation pose.')
                    if params.get('vision_backend', 'graspnet') not in MTC_PRINTER_VISION_BACKENDS:
                        raise InvalidTask('Invalid printer pick vision backend.')
                elif 'vision_backend' in params or params.get('mtc', {}).get('grasp_profile') == 'held_home':
                    raise InvalidTask('Held-home settings require the held-home destination.')
                if 'mtc' in params:
                    encode_spec(params['mtc'], physical=params['operation'] == 'run')
                    if (params['mtc'].get('grasp_profile') == FACE_GRASP_PROFILE
                            and (source, destination) != ('table', 'utm_platen')):
                        raise InvalidTask('The recorded UTM workflow requires transfer from table to UTM.')
            elif kind == 'MtcPrinterPick':
                if params.get('vision_backend', DEFAULTS[kind]['vision_backend']) not in MTC_PRINTER_VISION_BACKENDS:
                    raise InvalidTask('Invalid printer pick vision backend.')
                if params['printer'] not in MTC_PRINTERS:
                    raise InvalidTask('Choose a registered printer bed.')
                if params['arm'] not in ('left', 'right', 'auto'):
                    raise InvalidTask('Invalid printer pick arm.')
                if params['operation'] not in ('plan', 'run'):
                    raise InvalidTask('Printer pick operation must be plan or run.')
            elif kind == 'MtcTask':
                if params.get('operation', 'plan') not in ('plan', 'run'):
                    raise InvalidTask('MTC task operation must be plan or run.')
                for key in ('velocity', 'acceleration'):
                    _number(params.get(key, .1), 0, 1, key, exclusive=True)
                encode_graph(params['mtc_task'])
            elif kind == 'MoveTo':
                if params['group'] not in GROUPS: raise InvalidTask('Unsupported arm group.')
                if params.get('payload', 'any') not in ('any', 'specimen'):
                    raise InvalidTask('Invalid MoveTo payload condition.')
                if params.get('payload') == 'specimen' and (
                        params['group'] == 'both_arms' or params.get('gripper_mode', 'preserve') != 'preserve'):
                    raise InvalidTask('Specimen transport requires one arm and preserve gripper mode.')
                if params.get('gripper_mode', 'preserve') not in ('preserve', 'saved'): raise InvalidTask('Invalid MoveTo gripper mode.')
            elif kind == 'Gripper':
                if params['arm'] not in ARMS or params['command'] not in ('open', 'close'): raise InvalidTask('Invalid gripper action.')
            elif kind == 'ReplayTrajectory':
                valid_id(params['trajectory'])
                _number(params['speed'], .1, 1., 'speed')
            if kind in ('MoveTo', 'MtcMerge'):
                for key in (('state',) if kind == 'MoveTo' else ('left_state', 'right_state')):
                    _text(params[key], 160, key)
                    if any(c in params[key] for c in '{}\n\r\t'):
                        raise InvalidTask('State names cannot contain blackboard expressions or control characters.')
            if kind in ('MoveTo', 'GraspCandidate', 'MtcMerge'):
                for key in ('velocity', 'acceleration'): _number(params[key], 0, 1, key, exclusive=True)
        except ValueError as exc:
            raise InvalidTask(str(exc), nid) from exc
        for child in children: visit(child, depth + 1)
    visit(task.get('root'), 1)
    layout = task.get('layout', {})
    if not isinstance(layout, dict) or set(layout) - ids: raise InvalidTask('Layout refers to an unknown node.')
    for point in layout.values():
        if not isinstance(point, dict) or set(point) != {'x', 'y'}: raise InvalidTask('Invalid node layout.')
        for axis in ('x', 'y'): _number(point[axis], -1000000, 1000000, axis)
    return task


def first_specimen_use(node):
    """Arm = acquire, False = consume/ambiguous, None = unrelated."""
    kind, p = node['type'], node['params']
    if kind in ('MtcTransfer', 'MtcPrinterPick'):
        return p.get('arm','auto') if p.get('operation') == 'run' and p.get('source') != 'held' else False
    if p.get('payload') == 'specimen' or kind in ('GraspCandidate', 'ReplayTrajectory', 'Gripper'):
        return False
    if kind == 'MtcTask':
        def uses_object(graph):
            return any(n['type'] == 'ModifyPlanningScene' or
                       n['params'].get('object') == 'grasp_search_specimen' or
                       uses_object(n.get('children', {})) for n in graph.get('nodes', []))
        if uses_object(p['mtc_task']):
            return False
    if kind == 'Fallback':
        arms = {first_specimen_use(child) for child in node['children']}
        if not arms or not all(arms):
            return False
        return arms.pop() if len(arms) == 1 else 'mixed'
    for child in node['children']:
        use = first_specimen_use(child)
        if use is not None:
            return use
    return None


def mtc_plan_types(task):
    def inspect(node):
        kind = node['type']
        if kind == 'MtcTask':
            return {kind} if node['params'].get('operation', 'plan') == 'plan' else None
        if kind in ('MtcTransfer', 'MtcPrinterPick', *CONTACT_TYPES):
            return {'MtcTransfer' if kind in CONTACT_TYPES else kind} if node['params']['operation'] == 'plan' else None
        if kind == 'Wait':
            return set()
        if kind in ('Sequence', 'Fallback', 'Repeat', 'Retry'):
            children = [inspect(child) for child in node['children']]
            if all(child is not None for child in children):
                return set().union(*children)
        return None

    return inspect(task['root']) or set()


def mtc_plan_only(task):
    return bool(mtc_plan_types(task))


def to_xml(task, *, execution_revision=None, require_mtc_path=False):
    validate(task)
    if execution_revision is not None and (
            type(execution_revision) is not int or not 1 <= execution_revision <= MAX_EXECUTION_REVISION):
        raise InvalidTask('Invalid execution revision.')
    root = ET.Element('root', {'BTCPP_format': '4', 'main_tree_to_execute': task['id']})
    tree = ET.SubElement(root, 'BehaviorTree', {'ID': task['id']})
    def node_xml(node, parent):
        kind, p = node['type'], node['params']
        if kind == 'CallTask' and execution_revision is not None:
            raise InvalidTask('Resolve saved task calls before execution.', node['id'])
        attrs = {'name': node['id']}
        if kind in CONTACT_TYPES:
            tag=kind
            attrs.update(arm=p['arm'], source=p['frame'], destination=kind, operation=p['operation'],
                         mtc_spec=encode_contact(kind,p))
            if execution_revision is not None:
                attrs.update(task_id=task['id'], revision=str(execution_revision))
        elif kind == 'VLA':
            # Keep arbitrary prompts out of BT.CPP's blackboard syntax.
            tag = kind
            attrs['vla_spec'] = json.dumps(p, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode().hex()
        elif kind == 'Repeat':
            tag = 'Repeat' if p['mode'] == 'count' else 'RepeatFor'
            attrs.update({'num_cycles': str(p['count'])} if tag == 'Repeat' else {'seconds': str(p['duration_s'])})
        elif kind == 'Retry': tag = 'RetryUntilSuccessful'; attrs['num_attempts'] = str(p['attempts'])
        else:
            tag = {'Wait': 'RebotWait', 'MoveTo': 'RebotMoveTo', 'Gripper': 'RebotGripper'}.get(kind, kind)
            attrs.update({k: str(v) for k, v in p.items() if k not in ('mtc', 'mtc_task')})
            if kind == 'MoveTo': attrs.setdefault('gripper_mode', 'preserve')
            if kind == 'GraspCandidate':
                attrs.setdefault('mode', 'plan')
                attrs.setdefault('strategy', 'selected')
            if kind in ('MtcTransfer', 'MtcPrinterPick'):
                if kind == 'MtcPrinterPick':
                    attrs.setdefault('vision_backend', DEFAULTS[kind]['vision_backend'])
                if kind == 'MtcTransfer' and 'mtc' in p:
                    attrs['mtc_spec'] = encode_spec(p['mtc'])
                if execution_revision is not None:
                    attrs.update(task_id=task['id'], revision=str(execution_revision))
            if kind == 'MtcTask':
                for key in ('operation', 'velocity', 'acceleration'):
                    attrs.setdefault(key, str(DEFAULTS[kind][key]))
                try:
                    attrs['mtc_task_spec'] = encode_graph(
                        p['mtc_task'], require_path=require_mtc_path or execution_revision is not None,
                        physical=p.get('operation', 'plan') == 'run')
                except ValueError as exc:
                    raise InvalidTask(str(exc), node['id']) from exc
        element = ET.SubElement(parent, tag, attrs)
        for child in node['children']: node_xml(child, element)
    node_xml(task['root'], tree)
    ET.indent(root, space='  ')
    return ET.tostring(root, encoding='unicode') + '\n'


def from_xml(content):
    if not isinstance(content, str) or len(content.encode()) > 1048576 or re.search(r'<!|<\?(?!xml\s)', content, re.I):
        raise InvalidTask('External declarations, comments and processing instructions are not supported.')
    try: root = ET.fromstring(content)
    except (ET.ParseError, ValueError) as exc: raise InvalidTask('Invalid XML.') from exc
    if root.tag != 'root' or set(root.attrib) - {'BTCPP_format', 'main_tree_to_execute'} or root.get('BTCPP_format') != '4' or len(root) != 1:
        raise InvalidTask('Expected one BTCPP format 4 tree.')
    tree = root[0]
    if tree.tag != 'BehaviorTree' or set(tree.attrib) != {'ID'} or len(tree) != 1:
        raise InvalidTask('Expected one BehaviorTree with one root node.')
    tid = valid_id(tree.get('ID'))
    if root.get('main_tree_to_execute', tid) != tid: raise InvalidTask('Main tree does not match tree ID.')
    count = 0
    def parse(element, depth):
        nonlocal count
        count += 1
        if count > 256 or depth > 24: raise InvalidTask('Tree is too large.')
        if (element.text or '').strip() or (element.tail or '').strip(): raise InvalidTask('Unexpected XML text.')
        tag = element.tag
        kind = {'RepeatFor': 'Repeat', 'RetryUntilSuccessful': 'Retry', 'RebotWait': 'Wait', 'RebotMoveTo': 'MoveTo', 'RebotGripper': 'Gripper'}.get(tag, tag)
        if kind not in DEFAULTS: raise InvalidTask('Unsupported XML node: ' + tag)
        p = copy.deepcopy(DEFAULTS[kind]); attrs = dict(element.attrib); nid = attrs.pop('name', None); valid_id(nid)
        try:
            if tag == 'Repeat':
                if set(attrs) != {'num_cycles'}: raise ValueError()
                p.update(mode='count', count=int(attrs['num_cycles']))
            elif kind == 'VLA':
                if set(attrs) != {'vla_spec'}: raise ValueError()
                p = json.loads(bytes.fromhex(attrs['vla_spec']).decode())
                validate_vla(p)
            elif tag == 'RepeatFor':
                if set(attrs) != {'seconds'}: raise ValueError()
                p.update(mode='duration', duration_s=float(attrs['seconds']))
            elif tag == 'RetryUntilSuccessful':
                if set(attrs) != {'num_attempts'}: raise ValueError()
                p['attempts'] = int(attrs['num_attempts'])
            else:
                if kind == 'MoveTo':
                    attrs.setdefault('gripper_mode', 'preserve')
                    if 'payload' in attrs: p['payload'] = 'any'
                elif kind == 'GraspCandidate':
                    attrs.setdefault('mode', 'plan')
                    attrs.setdefault('strategy', 'selected')
                elif kind in CONTACT_TYPES:
                    mode,params=decode_contact(attrs.pop('mtc_spec',None))
                    if 'revision' in attrs:
                        if attrs.pop('task_id',None)!=tid or not 1<=int(attrs.pop('revision'))<=MAX_EXECUTION_REVISION:
                            raise ValueError()
                    if mode!=kind or attrs!=dict(arm=params['arm'],operation=params['operation'],
                                                source=params['frame'],destination=mode):
                        raise ValueError()
                    # Contact payloads have already been decoded and type checked.
                    p = attrs = params
                elif kind in ('MtcTransfer', 'MtcPrinterPick'):
                    if kind == 'MtcTransfer' and 'vision_backend' in attrs:
                        p['vision_backend'] = 'graspnet'
                    if kind == 'MtcTransfer' and 'through_home_to' in attrs:
                        p['through_home_to'] = ''
                    if kind == 'MtcPrinterPick':
                        attrs.setdefault('vision_backend', p['vision_backend'])
                    if 'task_id' in attrs or 'revision' in attrs:
                        revision = attrs.pop('revision', '')
                        if (attrs.pop('task_id', None) != tid or not re.fullmatch(r'[1-9][0-9]{0,18}', revision)
                                or int(revision) > MAX_EXECUTION_REVISION):
                            raise ValueError()
                    if kind == 'MtcTransfer' and 'mtc_spec' in attrs:
                        p['mtc'] = attrs['mtc'] = decode_spec(attrs.pop('mtc_spec'), physical=attrs.get('operation') == 'run')
                elif kind == 'MtcTask':
                    for key in ('operation', 'velocity', 'acceleration'):
                        attrs.setdefault(key, str(p[key]))
                    attrs['mtc_task'] = decode_graph(attrs.pop('mtc_task_spec', None))
                if set(attrs) != set(p): raise ValueError()
                if kind not in CONTACT_TYPES:
                    for key in p: p[key] = float(attrs[key]) if isinstance(p[key], (int, float)) else attrs[key]
        except (ValueError, TypeError): raise InvalidTask('Invalid XML ports.', nid)
        return {'id': nid, 'type': kind, 'label': kind, 'params': p, 'children': [parse(c, depth + 1) for c in element]}
    result = {'schema_version': 1, 'id': tid, 'name': tid, 'description': '', 'root': parse(tree[0], 1), 'layout': {}}
    validate(result)
    return result
