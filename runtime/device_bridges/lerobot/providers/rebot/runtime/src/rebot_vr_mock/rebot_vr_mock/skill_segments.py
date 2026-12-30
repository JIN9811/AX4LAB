"""Physical Skill Trajectory labels. All ranges are half-open frame intervals."""
from bisect import bisect_left
from datetime import datetime
import numpy as np

from .media_core import JOINT_NAMES
from .skill_nodes import by_node

LABELS = {
    'before': 'Observe the workcell before moving.',
    'observe': 'Move the wrist camera into view and locate the specimen.',
    'pick': 'Approach the specimen, close the gripper and lift it clear.',
    'scale': 'Carry the specimen to the weighing pan and release it.',
    'weigh': 'Clear the weighing pan with the fingers and measure the mass.',
    'regrasp': 'Grasp the specimen again and lift it from the pan.',
    'table': 'Set the specimen down on the table and open the gripper.',
    'turn': 'Regrasp the specimen and turn the printed {axis} axis upright.',
    'utm': 'Place the specimen on the lower UTM platen and release it.',
    'remove': 'Grasp the tested specimen and lift it clear of the lower platen.',
    'withdraw': 'Withdraw the specimen from the UTM and carry it to the collection tray.',
    'discard': 'Open the gripper to release the specimen into the collection tray.',
    'home': 'Withdraw the empty gripper and return home.',
}
PHASES = {
    'observe': 'observe', 'capture': 'observe', 'pregrasp': 'pick', 'grasp': 'pick', 'close': 'pick',
    'scale_front': 'scale', 'scale_carry': 'scale', 'scale_hover': 'scale', 'scale_place': 'scale',
    'scale_retreat': 'weigh', 'weigh': 'weigh', 'scale_regrasp': 'regrasp', 'scale_close': 'regrasp',
    'table_carry': 'table', 'table_place': 'table', 'table_pregrasp': 'turn', 'table_grasp': 'turn',
    'carry': 'utm', 'hover': 'utm', 'place': 'utm', 'retreat': 'home', 'return_home': 'home', 'home': 'home',
}


def nodes(root):
    yield root
    for child in root.get('children', []):
        yield from nodes(child)


def profile(task):
    transfers = [n['params'] for n in nodes(task['root']) if n['type'] in ('MtcPrinterPick','MtcTransfer')]
    sources = [p.get('source', '') for p in transfers]
    removal = 'utm_platen' in sources
    table = next((p['mtc']['table_regrasp'] for p in transfers if p.get('mtc',{}).get('table_regrasp')), {})
    arms = {p['arm'] for p in transfers if p.get('arm')}
    return dict(family='utm_removal' if removal else 'pickup' if transfers else 'motion',
                axis=table.get('axis','z') if transfers and not removal else None,
                source=next((s for s in sources if s and s!='held'), None),
                table_regrasp=table, arm=arms.pop() if len(arms)==1 else 'auto')


def recording_options(task):
    """Resolve the start marker and empty HOME targets from the authored graph."""
    transfers = [n for n in nodes(task['root']) if n['type'] == 'MtcTransfer']
    pickup = next((n for n in transfers if n['params'].get('mtc', {}).get('start_from_home')), None)
    if not pickup:
        return {}
    homes = []
    for node in transfers:
        spec = node['params'].get('mtc', {})
        if spec.get('grasp_profile') == 'held_home':
            continue
        for branch in spec.get('branches', ()):
            for stage in branch['stages']:
                if stage.get('target') == 'home':
                    homes.append('/'.join((node['id'], branch['id'], stage['id'])))
    return dict(start_from_home=True, pickup_node=pickup['id'], home_paths=homes)


def instruction_source(value):
    if value not in ('segment', 'task', 'grouped'):
        raise ValueError('Choose grouped, segment or task instructions.')
    return value


def group_prompts(task, presets):
    """Use the authored transfer to distinguish a direct pickup from a table regrasp."""
    transfers = [n['params'] for n in nodes(task['root']) if n['type'] == 'MtcTransfer']
    if not any(p.get('source', '').startswith('printer_') and p.get('mtc', {}).get('start_from_home')
               for p in transfers):
        return {}
    routes = [p['mtc'] for p in transfers if p.get('mtc', {}).get('grasp_profile') == 'weigh_transfer'
              and p.get('destination') == 'utm_platen']
    axes = {(route.get('table_regrasp') or {}).get('axis', 'z') for route in routes}
    if len(axes) != 1 or not axes <= {'x', 'y', 'z'}:
        return {}
    direct = axes == {'z'}
    def matches(row):
        for path, value in row.get('match', {}).items():
            obj = {'mtc': routes[0]}
            for key in path.split('.'):
                obj = obj.get(key) if isinstance(obj, dict) else None
            if obj != value:
                return False
        return True
    prompts = {row['group']: row['instruction'] for row in presets if row.get('group')
               and not (direct and row['group'] == 'table_place') and matches(row)}
    return prompts if 'axis_pick' in prompts else {}


def group_segments(prompts, stamps, events, run_id, arm):
    """One instruction per physical operation, independent of stage IDs and labels."""
    if not prompts or not len(stamps):
        return []
    # Markers include observed passages through blended paths. Loaded HOME
    # waypoints belong to the destination, never to the empty return.
    cuts = {0: 'printer_pick'}
    order = ('printer_pick', 'weigh', 'table_place', 'axis_pick', 'home')
    active = 0
    for event in events:
        if (event['time'] < stamps[0] or event.get('run_id') not in (None, run_id)
                or (arm in ('left', 'right') and event.get('arm') not in (None, arm))):
            continue
        phase = event['phase']
        if 'table_place' not in prompts and phase in (
                'scale_regrasp', 'scale_close', 'scale_attach', 'scale_lift', 'base_transit', 'home_transit'):
            skill = 'axis_pick'
        elif phase.startswith('scale_') or phase in ('weigh', 'read_weight'):
            skill = 'weigh'
        elif phase in ('base_transit', 'home_transit', 'table_carry', 'table_place',
                       'table_open', 'table_detach', 'table_retreat'):
            skill = 'table_place'
        elif phase.startswith('table_') or phase in ('carry', 'hover', 'place', 'utm_open', 'detach'):
            skill = 'axis_pick'
        elif phase in ('retreat', 'home') and active >= 3:
            skill = 'home'
        else:
            continue
        index = order.index(skill)
        if index <= active:
            continue
        frame = bisect_left(stamps, event['time'])
        if frame < len(stamps):
            cuts[frame] = skill
            active = index
    starts = sorted(cuts)
    return [dict(skill=cuts[start], instruction=prompts[cuts[start]], start=start, end=end)
            for start, end in zip(starts, starts[1:] + [len(stamps)])]


def training_range(bounds, count):
    """Return a half-open source interval. Existing takes use all recorded frames."""
    if bounds is None:
        return {'start': 0, 'end': count}
    if isinstance(bounds, dict):
        start, end = bounds.get('start'), bounds.get('end')
        if type(start) is int and type(end) is int and 0 <= start < end <= count:
            return {'start': start, 'end': end}
    raise ValueError('Choose a nonempty frame range within the recording.')


def clip_segments(rows, count, bounds):
    first, end = bounds['start'], bounds['end']
    return [{**row, 'start': max(first, row['start']) - first, 'end': min(end, row['end']) - first}
            for row in validate(rows, count) if row['end'] > first and row['start'] < end]


def training_segments(report):
    """Resolve the policy input separately from the recorded motion labels."""
    metadata = report['metadata']
    source = instruction_source(metadata.get('instruction_source', 'segment'))
    text = metadata.get('instruction', '')
    if source == 'task' and (not isinstance(text, str) or not text.strip() or len(text) > 512):
        raise ValueError('Enter the task instruction.')
    bounds = training_range(report.get('training_range'), report['frames'])
    rows = report['groups'] if source == 'grouped' else report['segments']
    segments = clip_segments(rows, report['frames'], bounds)
    for row in segments:
        label = row['instruction']
        if source == 'task':
            empty_home = metadata.get('start_from_home') and (
                row.get('node_path') in metadata.get('home_paths', ()) or
                (not row.get('node_path') and row['skill'] == 'home'))
            label = 'HOMEPOSE' if empty_home else text.strip()
        row['task'] = label
    return bounds, segments


def validate(segments, count):
    if not isinstance(segments, list) or not 1 <= len(segments) <= 128:
        raise ValueError('Add at least one skill segment.')
    cursor = 0
    result = []
    for row in segments:
        if not isinstance(row, dict):
            raise ValueError('Invalid segment.')
        start, end = row.get('start'), row.get('end')
        if type(start) is not int or type(end) is not int or start != cursor or not start < end <= count:
            raise ValueError('Use contiguous ranges from frame zero through the last frame.')
        key = row.get('skill')
        instruction = row.get('instruction')
        if not isinstance(key, str) or not key.strip() or len(key)>64:
            raise ValueError('Name each skill.')
        if not isinstance(instruction, str) or not instruction.strip() or len(instruction)>512:
            raise ValueError('Enter an instruction for every skill (up to 512 characters).')
        item = dict(skill=key.strip(), start=start, end=end, instruction=instruction.strip())
        for field in ('node_path', 'timing'):
            if isinstance(row.get(field), str):
                item[field] = row[field]
        result.append(item)
        cursor = end
    if cursor != count:
        raise ValueError('The last segment must end at the frame count.')
    return result


def _passages(markers, stamps, actions):
    # Locate blended waypoints in the recorded action, not by equal-duration cuts.
    for i, event in enumerate(markers):
        yield event
        joined = event.get('joined', [])
        if not joined:
            continue
        lo = bisect_left(stamps, event['time'])
        hi = bisect_left(stamps, markers[i+1]['time']) if i+1 < len(markers) else len(stamps)
        for (_, values), (following, _) in zip(joined, joined[1:]):
            columns = [j for j,key in enumerate(JOINT_NAMES) if key in values]
            if not columns or lo+1 >= hi:
                break
            target = [values[JOINT_NAMES[j]] for j in columns]
            lo += int(np.argmin(np.linalg.norm(actions[lo:hi, columns] - target, axis=1)))
            yield dict(time=float(stamps[lo]), phase=following, arm=event['arm'], inferred='accepted_waypoint')
            lo += 1


def segment(run, stamps, actions, markers, wall_offset, *, node_instructions=None):
    info = profile(run['snapshot'])
    removal = info['family'] == 'utm_removal'
    first = datetime.fromisoformat(run['started_at']).timestamp() - wall_offset
    markers = sorted((m for m in markers if first <= m['time'] and len(stamps) and m['time']<=stamps[-1]+.04),
                     key=lambda item:item['time'])
    events = list(_passages(markers, stamps, actions))
    arm = next((e['arm'] for e in reversed(events) if e['phase']=='close'), info['arm'])
    info['arm'] = arm
    cuts = {0:'before', bisect_left(stamps,first):'observe'}
    for event in events:
        phase = event['phase']
        label = PHASES.get(phase)
        if removal and label=='pick':
            label = 'remove'
        if removal and phase in ('exit','held_pose','withdraw','home'):
            label = 'withdraw'
        if label:
            cuts[bisect_left(stamps, event['time'])] = label
    if removal:
        # TR release and return may be a separate native MoveTo subtree.
        # Use measured command opening after the actual pickup in either arm.
        if arm in ('left','right') and len(stamps):
            finger = actions[:, 6 if arm=='left' else 13]
            close = next((bisect_left(stamps,e['time']) for e in reversed(events) if e['phase']=='close'),len(stamps))
            if close < len(finger)-1:
                opening = np.flatnonzero(finger[close:] - np.minimum.accumulate(finger[close:]) > .001)
                if len(opening):
                    index = close + int(opening[0])
                    cuts[index] = 'discard'
                    events.append(dict(phase='tr_open', time=float(stamps[index]), arm=arm, inferred='accepted_open'))
                    events.sort(key=lambda e:e['time'])
                    endpoint = np.flatnonzero(finger[index:] >= np.max(finger[index:]) - .0005)
                    if len(endpoint):
                        final = index + int(endpoint[0])+1
                        cuts[final] = 'home'
                        if node_instructions is not None and final < len(stamps):
                            events.append(dict(phase='home', time=float(stamps[final]), arm=arm,
                                               inferred='accepted_open_end'))
    if node_instructions is not None:
        events.sort(key=lambda e:e['time'])
        exact = by_node(run, stamps, events, wall_offset, node_instructions, LABELS['before'])
        if exact:
            return info, exact, events
    result = []
    for start, key in sorted(cuts.items()):
        if start >= len(stamps) or (result and result[-1]['skill']==key):
            continue
        if result:
            result[-1]['end'] = start
        instruction = LABELS[key].format(axis=(info['axis'] or '').upper())
        result.append(dict(start=start, end=len(stamps), skill=key, instruction=instruction))
    return info, result, events


def match(stamp, states, actions, tick):
    """Newest measured state at observation and first subsequent accepted target."""
    state = next((s for s in reversed(states) if s[0] <= stamp), None)
    action = next((a for a in actions if a[0] >= stamp), None)
    if not state or not action or stamp-state[0] > tick or action[0]-stamp > tick:
        raise ValueError('No measured state / accepted action within one tick')
    return state, action
