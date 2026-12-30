"""Editable X/Y examples derived from the saved, arm-specific Z route."""
from copy import deepcopy

from .mtc_spec import TABLE_HOME_TRANSIT, TABLE_REGRASP_STEPS


def table_home_stage(prefix='weigh-'):
    target, solver = TABLE_HOME_TRANSIT
    return dict(id=prefix + target, name='Pass HOME toward UTM', target=target, solver=solver)


def _english_labels(value):
    if isinstance(value, list):
        for child in value:
            _english_labels(child)
    elif isinstance(value, dict):
        if 'name' in value and not value['name'].isascii():
            key = value.get('target') or value.get('action') or value.get('operation') or value['id']
            value['name'] = {
                'current': 'Current robot state', 'connect': 'Move to printer observation',
                'camera_ik': 'Wrist camera IK', 'camera_pose': 'D405 bed view',
                'read_weight': 'Read mass if available', 'home_transit': 'Pass HOME toward table',
                'scale_retreat': 'Raise 10 mm to weigh', 'scale_regrasp': 'Return to scale grasp',
                'carry': 'Carry to UTM', 'place': 'Place on UTM', 'retreat': 'Withdraw from UTM',
            }.get(key, key.replace('_', ' ').replace('-', ' ').capitalize())
        for child in value.values():
            _english_labels(child)


def table_regrasp_task(source, axis):
    task = deepcopy(source)
    observe, pickup, transfer = task['root']['children']
    side = transfer['params']['arm']
    title = f'Printer → Scale → Table → UTM · {axis.upper()} · {side.title()}'
    task.update(id=f'printer-scale-table-{axis}-utm-{side}', name=title,
                description=f'Weigh, set down flat, regrasp without rescanning and turn the printed '
                            f'{axis.upper()} axis vertical for compression. Release on the platen and return home.')
    task['root']['label'] = title
    observe['label'] = 'Move to printer observation'
    pickup['label'] = 'Pick and withdraw from printer'
    transfer['label'] = 'Weigh, regrasp on table and place on UTM'
    for branch in pickup['params']['mtc']['branches']:
        branch['name'] = 'Pick and return to observation'
    spec = transfer['params']['mtc']
    spec['table_regrasp'] = dict(axis=axis, point_xy_m=[.345, .085 if side == 'left' else -.085], print_yaw_deg=0.)
    for i, branch in enumerate(spec['branches']):
        branch['name'] = 'Weigh and reorient on table'
        stages = branch['stages']
        index = next(j for j, stage in enumerate(stages) if stage.get('target') == 'carry')
        prefix = 'weigh-' if not i else f'weigh-{i}-'
        stages[index:index] = [dict(id=prefix+step[0], name=step[0].replace('_', ' ').capitalize(),
                                     **(dict(action=step[0]) if len(step) == 1 else
                                        dict(target=step[0], solver=step[1])))
                               for step in TABLE_REGRASP_STEPS] + [table_home_stage(prefix)]
    _english_labels(task['root'])
    return task
