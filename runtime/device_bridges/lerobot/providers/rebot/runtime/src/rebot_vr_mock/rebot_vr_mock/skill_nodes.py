"""Match passive execution evidence to saved MTC editor node addresses."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime


def _leaves(node):
    if not node.get('children'):
        yield node
    for child in node.get('children', ()):
        yield from _leaves(child)


def _native(graph, prefix):
    for node in graph.get('nodes', ()):
        path = prefix + '/' + node['id']
        yield path, node
        if node.get('children'):
            yield from _native(node['children'], path)


def _targets(owner):
    result = defaultdict(list)
    p = owner.get('params', {})
    for branch in (p.get('mtc') or {}).get('branches', ()):
        for step in branch['stages']:
            target = step.get('target') or step.get('action') or step.get('operation')
            address = '/'.join((owner['id'], branch['id'], step['id']))
            result[target].append((address, step.get('name') or step['id']))
    for path, node in _native(p.get('mtc_task') or {}, owner['id']):
        params = node['params']
        target = params.get('pose') or params.get('target') or params.get('operation')
        if target:
            result[target].append((path, node.get('name') or node['id']))
    return result


def by_node(run, stamps, events, wall_offset, instructions, before):
    """Use actual node starts, phase markers and evidenced blended waypoints.

    Missing or ambiguous boundaries stay at the enclosing node. Two markers
    in one camera frame cannot form separate nonempty intervals.
    """
    leaves = {node['id']: node for node in _leaves(run['snapshot']['root']) if node.get('id')}
    targets = {key: _targets(owner) for key, owner in leaves.items()}
    timeline = []
    active = None
    for row in run.get('events', ()):
        key = row.get('node_id')
        if key not in leaves or not row.get('time'):
            continue
        if row.get('status') == 'RUNNING' and active != key:
            active = key
        elif key == active and row.get('status') in ('SUCCESS', 'FAILURE', 'IDLE', 'SKIPPED'):
            active = None
        else:
            continue
        time = datetime.fromisoformat(row['time']).timestamp() - wall_offset
        timeline.append((time, active))
    if not timeline or not len(stamps):
        return None

    cuts = {0: ('', 'before', before, 'pre_roll', -1)}
    times = [time for time, _ in timeline]
    for epoch, (time, key) in enumerate(timeline):
        if key:
            owner = leaves[key]
            label = owner.get('label') or owner['type']
            cuts[bisect_left(stamps, time)] = (key, key, label, 'node_start', epoch)

    aliases = {'approach':'grasp', 'weigh':'read_weight', 'utm_open':'open',
               'release':'open', 'tr_open':'open', 'touchdown':'place'}
    for event in events:
        epoch = bisect_right(times, event['time']) - 1
        if epoch < 0:
            continue
        key = timeline[epoch][1]
        if not key:
            continue
        params = leaves[key].get('params', {})
        arm = params.get('arm') or (params.get('mtc_task') or {}).get('group', '').removesuffix('_arm')
        if arm in ('left', 'right') and event.get('arm') in ('left', 'right') and arm != event['arm']:
            continue
        phase = event['phase']
        matches = targets[key].get(aliases.get(phase, phase), ())
        if len(matches) != 1:
            continue
        path, label = matches[0]
        event['node_path'] = path
        frame = bisect_left(stamps, event['time'])
        if frame in cuts and cuts[frame][-1] > epoch:
            continue
        cuts[frame] = (path, path.rsplit('/', 1)[-1], label, event.get('inferred', 'marker'), epoch)

    rows = []
    previous = None
    for start, (path, skill, label, timing, epoch) in sorted(cuts.items()):
        if start >= len(stamps) or previous == (path, epoch):
            continue
        previous = path, epoch
        if rows:
            rows[-1]['end'] = start
        row = dict(skill=skill, start=start, end=len(stamps), instruction=instructions.get(path) or label)
        if path:
            row.update(node_path=path, timing=timing)
        rows.append(row)
    return rows
