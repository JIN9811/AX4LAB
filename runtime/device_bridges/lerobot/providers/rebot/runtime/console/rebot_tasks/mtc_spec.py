"""Serializable MTC transfer rules shared by Tasks and the planning worker."""
import base64
import binascii
import json
import math
import re

MAX_SPEC_PORT = 32768
IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
PORT = re.compile(r'[A-Za-z0-9_-]+')
ARM_TARGETS = ('pregrasp', 'grasp', 'lift', 'carry', 'place', 'retreat')
HELD_HOME_PROFILE = 'held_home'
WEIGH_TRANSFER_PROFILE = 'weigh_transfer'
HELD_PLACE_PROFILE = 'held_place'
HELD_PLACE_STEPS = (
    ('carry', 'ompl'), ('hover', 'cartesian'), ('place', 'cartesian'),
    ('open', 'joint'), ('detach',), ('retreat', 'cartesian'), ('exit', 'cartesian'), ('home', 'ompl'),
)
WEIGH_WAYPOINTS = {'scale_front': ('scale_carry',), 'base_transit': ('home_transit', 'carry'), 'home_transit': ('carry',)}
TABLE_REGRASP_STEPS = (
    ('table_carry', 'seeded_ompl'), ('table_place', 'cartesian'), ('table_open', 'joint'),
    ('table_detach',), ('table_retreat', 'cartesian'), ('table_pregrasp', 'seeded_ompl'),
    ('table_allow_contact',), ('table_grasp', 'cartesian'), ('table_close', 'joint'),
    ('table_attach',), ('table_lift', 'cartesian'), ('restore_table_collision',),
)
TABLE_HOME_TRANSIT = ('table_home_transit', 'ompl')


def with_table_regrasp(steps, *, via_home=False):
    carry = steps.index(('carry', 'seeded_ompl'))
    transit = (TABLE_HOME_TRANSIT,) if via_home else ()
    return steps[:carry] + TABLE_REGRASP_STEPS + transit + steps[carry:]


WEIGH_LEGACY_RUN_STEPS = (
    ('scale_carry', 'seeded_ompl'), ('scale_hover', 'cartesian'), ('scale_place', 'cartesian'),
    ('scale_open', 'joint'), ('scale_detach',), ('scale_retreat', 'cartesian'),
    ('read_weight', 'external'), ('scale_allow_contact',), ('scale_regrasp', 'cartesian'),
    ('scale_close', 'joint'), ('scale_attach',), ('scale_lift', 'cartesian'),
    ('restore_scale_collision',), ('carry', 'seeded_ompl'), ('hover', 'cartesian'),
    ('place', 'cartesian'), ('open', 'joint'), ('detach',), ('retreat', 'cartesian'), ('home', 'ompl'),
)
WEIGH_RUN_STEPS = tuple(step for step in WEIGH_LEGACY_RUN_STEPS
                        if step[0] not in ('scale_retreat', 'scale_regrasp'))
WEIGH_SCENE_ACTIONS = tuple(step[0] for step in WEIGH_RUN_STEPS if len(step) == 1)
HELD_ARM_TARGETS = ('pregrasp', 'grasp', 'lift', 'exit', 'observation', 'home')
HELD_RUN_STEPS = (('pregrasp', 'ompl'), ('grasp', 'cartesian'), ('close', 'joint'), ('attach',),
                  ('lift', 'cartesian'), ('restore_source_collision',), ('exit', 'cartesian'), ('home', 'ompl'))
HELD_OBSERVATION_STEPS = (*HELD_RUN_STEPS[:-1], ('observation', 'ompl'))
FACE_GRASP_PROFILE = 'specimen_faces'
FACE_ARM_TARGETS = ('pregrasp', 'grasp', 'lift', 'carry', 'hover', 'place', 'retreat', 'home')
FINGER_TARGETS = ('close', 'open')
SCENE_ACTIONS = ('attach', 'restore_source_collision', 'detach')
RUN_STEPS = (
    ('target', 'pregrasp'), ('target', 'grasp'), ('target', 'close'), ('action', 'attach'),
    ('target', 'lift'), ('action', 'restore_source_collision'), ('target', 'carry'),
    ('target', 'place'), ('target', 'open'), ('action', 'detach'), ('target', 'retreat'),
)
FACE_RUN_STEPS = (
    ('pregrasp', 'seeded_ompl'), ('grasp', 'cartesian'), ('close', 'joint'), ('attach',),
    ('lift', 'cartesian'), ('restore_source_collision',), ('carry', 'seeded_ompl'),
    ('hover', 'cartesian'), ('place', 'cartesian'), ('open', 'joint'), ('detach',),
    ('retreat', 'cartesian'), ('home', 'ompl'),
)


def _entry(entry, fields, ids):
    if not isinstance(entry, dict) or set(entry) != fields:
        raise ValueError('Invalid MTC stage or branch fields.')
    ident, name = entry['id'], entry['name']
    if not isinstance(ident, str) or not IDENTIFIER.fullmatch(ident) or ident in ids:
        raise ValueError('MTC stage and branch IDs must be valid and unique.')
    if (not isinstance(name, str) or not 1 <= len(name) <= 160 or not name.strip()
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 or 0xd800 <= ord(char) <= 0xdfff
                   for char in name)):
        raise ValueError('MTC stage and branch names must be single-line and 1–160 characters.')
    ids.add(ident)


def _validate_regrasp(config):
    if (not isinstance(config, dict) or set(config) != {'axis', 'point_xy_m', 'print_yaw_deg'}
            or config['axis'] not in ('x', 'y') or not isinstance(config['point_xy_m'], list)
            or len(config['point_xy_m']) != 2 or any(type(value) not in (int, float)
                or not math.isfinite(value) for value in (*config['point_xy_m'], config['print_yaw_deg']))):
        raise ValueError('Table regrasp requires a print axis (x/y), XY in metres and a print yaw in degrees.')


def validate_spec(spec, *, physical=False):
    if (not isinstance(spec, dict)
            or not {'strategy', 'branches'} <= spec.keys() <= {
                'strategy', 'branches', 'grasp_profile', 'during_grasp', 'start_from_home', 'table_regrasp', 'placement_radius_mm'}):
        raise ValueError('MTC planning requires a strategy and ordered branches.')
    face_grasp = spec.get('grasp_profile') == FACE_GRASP_PROFILE
    held_home = spec.get('grasp_profile') == HELD_HOME_PROFILE
    if 'start_from_home' in spec:
        if spec['start_from_home'] is not True or not held_home or 'during_grasp' in spec:
            raise ValueError('Start from HOME requires a held pickup without a parallel contact task.')
    if 'during_grasp' in spec:
        from .contact import validate_overlap
        if not held_home:
            raise ValueError('Parallel contact requires a held pickup.')
        validate_overlap(spec['during_grasp'])
    weigh_transfer = spec.get('grasp_profile') == WEIGH_TRANSFER_PROFILE
    table = 'table_regrasp' in spec
    if table:
        if not weigh_transfer:
            raise ValueError('Table regrasp is a weigh-transfer option.')
        _validate_regrasp(spec['table_regrasp'])
    weigh_steps = with_table_regrasp(WEIGH_LEGACY_RUN_STEPS, via_home=True) if table else WEIGH_LEGACY_RUN_STEPS
    scene_actions = tuple(step[0] for step in weigh_steps if len(step) == 1) if weigh_transfer else SCENE_ACTIONS
    held_place = spec.get('grasp_profile') == HELD_PLACE_PROFILE
    if 'placement_radius_mm' in spec:
        radius = spec['placement_radius_mm']
        if not held_place or type(radius) not in (int, float) or not math.isfinite(radius) or radius < 0:
            raise ValueError('Bed placement radius must be a finite non-negative distance in mm.')
    if held_place:
        scene_actions = ('detach',)
    profile = face_grasp or held_home or weigh_transfer or held_place
    if 'grasp_profile' in spec and not profile:
        raise ValueError('Unsupported MTC grasp profile.')
    if spec['strategy'] not in ('fallbacks', 'alternatives'):
        raise ValueError('Select Fallbacks or Alternatives for MTC candidates.')
    branches = spec['branches']
    if not isinstance(branches, list) or not 1 <= len(branches) <= 4:
        raise ValueError('MTC planning requires 1–4 candidate branches.')
    ids = {'task', 'scene', 'fallbacks'}
    for branch in branches:
        _entry(branch, {'id', 'name', 'stages'}, ids)
        stages = branch['stages']
        limit = 24 + len(TABLE_REGRASP_STEPS) if table else 24 if weigh_transfer else 14
        if not isinstance(stages, list) or not 1 <= len(stages) <= limit:
            raise ValueError(f'Each MTC candidate branch requires 1–{limit} stages.')
        sequence = []
        for stage in stages:
            if isinstance(stage, dict) and 'operation' in stage:
                _entry(stage, {'id', 'name', 'operation', 'timeout_s'}, ids)
                timeout = stage['timeout_s']
                if (not weigh_transfer or stage['operation'] != 'read_weight'
                        or type(timeout) not in (int, float) or not math.isfinite(timeout)
                        or not 0 < timeout <= 120):
                    raise ValueError('Invalid MTC measurement operation or timeout.')
                sequence.append(('read_weight', 'external'))
                continue
            if isinstance(stage, dict) and 'action' in stage:
                _entry(stage, {'id', 'name', 'action'}, ids)
                if (stage['action'] not in scene_actions
                        or held_home and stage['action'] == 'detach'):
                    raise ValueError('Unsupported MTC planning scene action.')
                sequence.append((stage['action'],) if profile else ('action', stage['action']))
                continue
            waypoint = weigh_transfer and stage.get('target') in WEIGH_WAYPOINTS
            retreat_offset = stage.get('target') == 'retreat' and 'offset_m' in stage
            _entry(stage, {'id', 'name', 'target', 'solver'} | ({'offset_m'} if
                (waypoint and stage['target'] != 'home_transit') or retreat_offset else set()), ids)
            if retreat_offset:
                offset = stage['offset_m']
                if (not isinstance(offset, list) or len(offset) != 3 or
                        any(type(x) not in (int, float) or not math.isfinite(x) or abs(x)>1 for x in offset)):
                    raise ValueError('Retreat requires a finite world XYZ offset in metres.')
            if waypoint:
                named_home = stage['target'] == 'home_transit'
                offset = [0.,0.,0.] if named_home else stage['offset_m']
                solvers = ('ompl',) if named_home else ('cartesian', 'seeded_ompl') if stage['target'] == 'base_transit' else ('seeded_ompl',)
                if (stage['solver'] not in solvers or not isinstance(offset, list) or len(offset) != 3
                        or any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1 for x in offset)):
                    raise ValueError('Waypoint requires a finite world XYZ offset in metres.')
                following = WEIGH_WAYPOINTS[stage['target']]
                if table:
                    following = tuple('table_carry' if target == 'carry' else target for target in following)
                if physical and (stages.index(stage)+1 >= len(stages)
                        or stages[stages.index(stage)+1].get('target') not in following):
                    raise ValueError('A transit waypoint must continue through the authored HOME/carry route.')
                continue
            target, solver = stage['target'], stage['solver']
            if weigh_transfer:
                if (target, solver) not in tuple(s for s in weigh_steps if len(s) == 2 and s[1] != 'external'):
                    raise ValueError('Unsupported weigh-transfer target or solver.')
            elif held_place:
                if (target, solver) not in HELD_PLACE_STEPS:
                    raise ValueError('Unsupported bed placement target or solver.')
            elif held_home:
                if (target, solver) not in tuple(s for s in (*HELD_RUN_STEPS, ('observation','ompl')) if len(s) == 2):
                    raise ValueError('Unsupported held-home target or solver.')
            elif not (target in ARM_TARGETS and solver in ('ompl', 'cartesian')
                    or target in FINGER_TARGETS and solver == 'joint'
                    or face_grasp and (target == 'hover' and solver == 'cartesian'
                                       or target == 'home' and solver == 'ompl'
                                       or target in ('pregrasp', 'carry') and solver == 'seeded_ompl')):
                raise ValueError('The selected MTC solver does not support this target.')
            sequence.append((target, solver) if profile else ('target', target))
        expected = (HELD_PLACE_STEPS if held_place else WEIGH_RUN_STEPS if weigh_transfer
                    else HELD_RUN_STEPS if held_home else FACE_RUN_STEPS if face_grasp else RUN_STEPS)
        allowed = ((expected, WEIGH_LEGACY_RUN_STEPS) if weigh_transfer else
                   (expected, expected[:-1], HELD_OBSERVATION_STEPS,
                    (*HELD_OBSERVATION_STEPS, ('home','ompl'))) if held_home else (expected,))
        if held_place:
            allowed += (tuple(step for step in expected if step[0] != 'exit'),)
        if table:
            # Keep saved routes without a second HOME executable and editable.
            allowed = tuple(with_table_regrasp(steps, via_home=TABLE_HOME_TRANSIT in sequence) for steps in allowed)
        if physical and tuple(sequence) not in allowed:
            if face_grasp:
                raise ValueError('Changing the specimen face MTC stage order or solvers requires the Plan only operation.')
            raise ValueError('A changed MTC stage sequence requires the Plan only operation.')
    return spec


def encode_spec(spec, *, physical=False):
    payload = json.dumps(validate_spec(spec, physical=physical), ensure_ascii=False,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    encoded = base64.urlsafe_b64encode(payload).decode('ascii').rstrip('=')
    if len(encoded) > MAX_SPEC_PORT:
        raise ValueError('MTC configuration is too large. Shorten stage and branch names.')
    return encoded


def decode_spec(wire, *, physical=False):
    if not isinstance(wire, str) or not 1 <= len(wire) <= MAX_SPEC_PORT or not PORT.fullmatch(wire):
        raise ValueError('Invalid encoded MTC configuration.')
    try:
        raw = base64.b64decode(wire + '=' * (-len(wire) % 4), altchars=b'-_', validate=True)
        spec = json.loads(raw.decode('utf-8'))
    except (binascii.Error, ValueError, RecursionError) as exc:
        raise ValueError('Invalid encoded MTC configuration.') from exc
    return validate_spec(spec, physical=physical)
