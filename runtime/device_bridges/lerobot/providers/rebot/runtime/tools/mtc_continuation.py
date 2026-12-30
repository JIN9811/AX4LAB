"""Look ahead only across explicitly adjacent saved MTC transfer nodes."""
import copy
import json
import os
from urllib.request import urlopen
from urllib.parse import quote


def task_api_url():
    # Resolve continuation against the executor that owns the run. The Isaac
    # gateway installs an immutable task snapshot on its isolated console.
    return 'http://127.0.0.1:8789' if os.environ.get('ROS_DOMAIN_ID') == '75' else 'http://127.0.0.1:8787'


def following_transfer(task, node_id):
    def visit(node):
        children = node.get('children', [])
        if node['type'] == 'Sequence':
            for current, following in zip(children, children[1:]):
                if current['id'] != node_id:
                    continue
                p, q = current.get('params', {}), following.get('params', {})
                if (current['type'] == following['type'] == 'MtcTransfer'
                        and p.get('destination') == 'held_home' and q.get('source') == 'held'
                        and (q.get('mtc', {}).get('grasp_profile') == 'weigh_transfer'
                             or (q.get('mtc', {}).get('grasp_profile') == 'held_place'
                                 and p.get('source') == 'utm_platen' and not p.get('through_home_to')
                                 and q.get('destination') == 'printer_' + q.get('arm', '')))
                        and p.get('arm') in ('auto', q.get('arm'))
                        and p.get('operation') == q.get('operation')):
                    return copy.deepcopy(following)
        for child in children:
            result = visit(child)
            if result is not None:
                return result
        return None
    return visit(task['root'])


def resolve_execution(job):
    if job.get('run_id') or not job.get('project_id') or not job.get('node_id'):
        return
    with urlopen(task_api_url()+'/api/status', timeout=3) as response:
        current = json.load(response).get('active_run')
    if current and current['task_id'] == job['project_id'] and current['revision'] == job['revision']:
        job['run_id'] = current['id']


def load_continuation(job):
    resolve_execution(job)
    if not job.get('run_id') or not job.get('node_id'):
        return None
    url = task_api_url()+'/api/tasks/' + quote(job['project_id'], safe='')
    with urlopen(url, timeout=3) as response:
        record = json.load(response)
    if record['revision'] != job['revision']:
        raise RuntimeError('Saved task changed before resolving its connected transfer')
    following = following_transfer(record['task'], job['node_id'])
    if following is None:
        return None
    params = following['params']
    return dict(job, node_id=following['id'], side=params['arm'], source=params['source'],
                destination=params['destination'], operation=params['operation'], mtc=params['mtc'])


def continuation_key(job):
    return (job.get('run_id'), job.get('node_id'))
