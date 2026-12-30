"""CLI shares the web API; lifecycle controls only the task-console container."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
CONTAINER = 'rebot-task-console'
IMAGE = 'rebot-tasks:jazzy'
DATA = ROOT / '.runtime' / 'task-console'
URL = os.environ.get('REBOT_TASKS_URL', 'http://127.0.0.1:8787')


def request(path, method='GET', data=None):
    headers = {}
    if method != 'GET': headers['X-Rebot-Token'] = request('/session')['token']
    if data is not None: headers['Content-Type'] = 'application/json'
    req = Request(URL + '/api' + path, data=json.dumps(data).encode() if data is not None else None, headers=headers, method=method)
    try:
        with urlopen(req, timeout=15) as response:
            value = response.read().decode()
            return json.loads(value) if 'application/json' in response.headers.get('Content-Type', '') else value
    except HTTPError as exc:
        try: message = json.loads(exc.read())['error']
        except Exception: message = str(exc)
        raise RuntimeError(message) from exc
    except (URLError, ConnectionError, TimeoutError) as exc: raise RuntimeError('Console unavailable. Start it with rebot-tasks start.') from exc


def docker(*args, check=True):
    return subprocess.run(['docker', *map(str, args)], check=check, text=True, capture_output=True, timeout=65)


def console_environment(existing):
    env = dict(item.split('=', 1) for item in existing['Config'].get('Env', []) if '=' in item)
    try:
        mode, domain = env['REBOT_TASKS_MODE'], int(env['ROS_DOMAIN_ID'])
        if mode not in ('planning', 'simulation'): raise ValueError(mode)
        return mode, domain
    except (KeyError, ValueError) as exc:
        raise RuntimeError('Managed console has an invalid saved mode or ROS domain.') from exc


def inspect_console():
    """Only adopt a console whose label and bind mounts identify this workspace."""
    result = docker('inspect', CONTAINER, check=False)
    if result.returncode:
        if 'no such' in result.stderr.lower(): return None
        raise RuntimeError('Cannot inspect task console: ' + result.stderr.strip())
    existing, = json.loads(result.stdout)
    labels = existing['Config'].get('Labels') or {}
    if labels.get('rebot.tasks') != '1':
        raise RuntimeError('Container name belongs to another application.')
    workspace = labels.get('rebot.tasks.workspace')
    if workspace and Path(workspace).resolve() != ROOT.resolve():
        raise RuntimeError('Task console belongs to another workspace.')
    mode, _ = console_environment(existing)
    mounts = {item['Destination']: item for item in existing.get('Mounts', [])}
    expected = [('/data', DATA, True)]
    if mode == 'planning': expected.append(('/workspace', ROOT, False))
    for destination, source, writable in expected:
        mount = mounts.get(destination, {})
        if (mount.get('Type') != 'bind' or not mount.get('Source')
                or Path(mount['Source']).resolve() != source.resolve()
                or mount.get('RW') is not writable):
            raise RuntimeError(f'Task console has an unexpected {destination} mount; refusing to reuse it.')
    return existing


def wait_for_backend():
    for _ in range(40):
        try:
            value = request('/status')
            if value.get('backend', {}).get('connected') is True: return
        except RuntimeError: pass
        state = docker('inspect', '-f', '{{.State.Running}}', CONTAINER, check=False)
        if state.returncode or state.stdout.strip() != 'true':
            raise RuntimeError('Console startup failed. See rebot-tasks logs.')
        time.sleep(.5)
    raise RuntimeError('Console has not connected to its BT runtime. See rebot-tasks logs.')


def lifecycle(args):
    if args.command == 'build':
        subprocess.run(['npm', 'ci'], cwd=ROOT/'console/web', check=True)
        subprocess.run(['npm', 'run', 'build'], cwd=ROOT/'console/web', check=True)
        subprocess.run(['docker', 'build', '-t', 'rebot-tasks-deps:jazzy', '-f', str(ROOT/'console/Dockerfile'), str(ROOT)], check=True)
        subprocess.run(['docker', 'build', '-t', IMAGE, '-f', str(ROOT/'console/Dockerfile.runtime'), str(ROOT)], check=True)
        return
    existing = inspect_console()
    if args.command == 'stop':
        if existing and getattr(args, 'planning_only', False) and console_environment(existing) != ('planning', 73):
            return False
        if existing and existing['State']['Running']:
            print(docker('stop', '--time', '45', CONTAINER).stdout.strip())
            return True
        else: print('Task console already stopped.')
        return False
    if args.command == 'logs':
        if not existing: raise RuntimeError('Task console has not been started.')
        subprocess.run(['docker', 'logs', '--tail', str(args.lines), CONTAINER], check=True); return
    mode, domain = args.mode, 178 if args.mode == 'simulation' else args.ros_domain
    if existing and getattr(args, 'preserve_existing', False):
        saved_mode, saved_domain = console_environment(existing)
        if getattr(args, 'require_planning', False) and (saved_mode, saved_domain) != ('planning', 73):
            raise RuntimeError('Saved task console uses another mode or ROS domain; stop and select the intended environment explicitly.')
        mode, domain = saved_mode, saved_domain
    running = bool(existing and existing['State']['Running'])
    if running:
        saved_mode, saved_domain = console_environment(existing)
        if saved_mode != mode: raise RuntimeError('Console is already running in another mode. Stop it before changing mode.')
        if saved_domain != domain:
            raise RuntimeError('Console is connected to another ROS domain. Stop it before changing environments.')
        wait_for_backend()
        if getattr(args, 'manage_gateway', True):
            from .gateway_control import start as start_gateway
            start_gateway()
        print('http://127.0.0.1:8787/')
        return {'started': False, 'mode': mode, 'ros_domain': domain}
    if docker('image', 'inspect', IMAGE, check=False).returncode: raise RuntimeError('Runtime image missing. Run rebot-tasks build first.')
    if mode == 'planning' and not args.external_planning:
        planning = docker('inspect', '-f', '{{.State.Running}}', 'rebot-planning', check=False)
        if planning.returncode or planning.stdout.strip() != 'true':
            raise RuntimeError('Existing planning session is not running. Start rebot-planning separately; this command does not power motors.')
    if existing: docker('rm', CONTAINER)
    DATA.mkdir(parents=True, exist_ok=True)
    if not (DATA/'tasks').exists() or not list((DATA/'tasks').glob('*.json')):
        from .store import TaskStore
        store = TaskStore(DATA)
        for name in ('workflow-demo.json', 'held-specimen-return.json', 'grasp-candidate.json', 'printer-pick.json'):
            sample = json.loads((ROOT/'console/examples'/name).read_text())
            store.save(sample['id'], sample, None)
        from .contact_examples import bed_clear, parallel_pick
        from .table_regrasp_examples import table_regrasp_task
        for side in ('left','right'):
            source = json.loads((ROOT/'console/examples'/f'printer-scale-utm-{side}.json').read_text())
            for sample in (bed_clear(side), parallel_pick(source,side), source,
                           table_regrasp_task(source, 'x'), table_regrasp_task(source, 'y')):
                store.save(sample['id'],sample,None)
    command = ['run', '-d', '--name', CONTAINER, '--label', 'rebot.tasks=1', '--label', f'rebot.tasks.workspace={ROOT.resolve()}', '--user', f'{os.getuid()}:{os.getgid()}', '--init', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '-e', 'HOME=/tmp/rebot-task-home', '-e', f'ROS_DOMAIN_ID={domain}', '-e', f'REBOT_TASKS_MODE={mode}', '-e', 'PYTHONUNBUFFERED=1', '-e', 'ROS_LOCALHOST_ONLY=1', '-v', f'{DATA}:/data']
    command += ['-v', f'{ROOT}/console:/opt/rebot-tasks/console:ro']
    if mode == 'planning': command += ['--network', 'host', '--ipc', 'host', '-v', f'{ROOT}:/workspace:ro']
    else: command += ['--network', 'bridge', '-p', '127.0.0.1:8787:8787', '-e', 'REBOT_TASKS_HTTP_HOST=0.0.0.0']
    command += [IMAGE]
    docker(*command)
    try:
        wait_for_backend()
        if getattr(args, 'manage_gateway', True):
            from .gateway_control import start as start_gateway
            start_gateway()
    except BaseException:
        docker('stop', '--time', '45', CONTAINER)
        raise
    print(f'http://127.0.0.1:8787/ ({mode}; ROS domain {domain})')
    return {'started': True, 'mode': mode, 'ros_domain': domain}


def parser():
    p = argparse.ArgumentParser(description='AX4LAB Tasks — web/CLI for BehaviorTree.ROS2')
    sub = p.add_subparsers(dest='command', required=True)
    start = sub.add_parser('start'); start.add_argument('--mode', choices=['simulation','planning'], default='simulation'); start.add_argument('--ros-domain', type=int, default=73)
    start.add_argument('--external-planning', action='store_true', help='Attach an existing ROS planning environment without requiring the managed rebot-planning container.')
    sub.add_parser('stop'); sub.add_parser('build'); sub.add_parser('status')
    logs = sub.add_parser('logs'); logs.add_argument('--lines', type=int, default=80)
    tasks = sub.add_parser('task').add_subparsers(dest='task_command', required=True)
    listing = tasks.add_parser('list').add_mutually_exclusive_group()
    listing.add_argument('--archived', action='store_true', help='List archived tasks only.')
    listing.add_argument('--all', action='store_true', help='List active and archived tasks.')
    for action in ('show','xml','delete','archive','restore'):
        q=tasks.add_parser(action); q.add_argument('id')
        if action in ('delete','archive','restore'): q.add_argument('--revision',type=int,required=True)
    for action in ('save','validate','import'):
        q=tasks.add_parser(action); q.add_argument('file',type=Path)
        if action=='save': q.add_argument('--revision',type=int)
    run = sub.add_parser('run');run.add_argument('id');run.add_argument('--revision',type=int,required=True);run.add_argument('--mode',choices=['simulation','planning'],required=True)
    for action in ('cancel','resolve','result'):
        q=sub.add_parser(action);q.add_argument('id',nargs='?')
    sub.add_parser('history')
    sub.add_parser('connector')
    pose=sub.add_parser('pose').add_subparsers(dest='pose_command', required=True)
    save=pose.add_parser('save'); save.add_argument('name'); save.add_argument('--arm',choices=['left','right','both'],default='both')
    trajectories=sub.add_parser('trajectory').add_subparsers(dest='trajectory_command',required=True)
    for action in ('list','status','stop','cancel'): trajectories.add_parser(action)
    record=trajectories.add_parser('record'); record.add_argument('name'); record.add_argument('--arm',choices=['left','right','both'],default='both')
    return p


def main():
    args = parser().parse_args()
    try:
        if args.command in ('start','stop','build','logs'): lifecycle(args); return
        if args.command=='status': result=request('/status')
        elif args.command=='connector': result=request('/connector')
        elif args.command=='pose': result=request('/teaching/pose','POST',{'name':args.name,'arm':args.arm})
        elif args.command=='trajectory':
            action=args.trajectory_command
            if action=='list': result=request('/trajectories')
            elif action=='status': result=request('/teaching/status')
            elif action=='record': result=request('/teaching/trajectory','POST',{'action':'start','name':args.name,'arm':args.arm})
            else: result=request('/teaching/trajectory','POST',{'action':action})
        elif args.command=='history': result=request('/runs')
        elif args.command=='run': result=request('/runs','POST',{'task_id':args.id,'revision':args.revision,'mode':args.mode})
        elif args.command in ('cancel','resolve','result'):
            ident=args.id or (request('/status')['active_run'] or {}).get('id')
            if not ident: raise RuntimeError('No active run. Specify a run ID from history.')
            result=request('/runs/'+ident) if args.command=='result' else request('/runs/'+ident+'/'+args.command,'POST',{})
        elif args.command=='task':
            action=args.task_command
            if action=='list': result=request('/tasks' + ('?archived=all' if args.all else '?archived=true' if args.archived else ''))
            elif action=='show': result=request('/tasks/'+args.id)
            elif action=='xml': result=request('/tasks/'+args.id+'/xml')
            elif action=='delete': result=request('/tasks/'+args.id+'?revision='+str(args.revision),'DELETE',{})
            elif action in ('archive','restore'): result=request('/tasks/'+args.id+'/'+action,'POST',{'revision':args.revision})
            else:
                content=args.file.read_text()
                if action=='import': result=request('/import','POST',{'format':'xml' if args.file.suffix.lower()=='.xml' else 'json','content':content})
                else:
                    task=json.loads(content)
                    result=request('/validate','POST',{'task':task}) if action=='validate' else request('/tasks/'+task['id'],'PUT',{'task':task,'revision':args.revision})
        print(result if isinstance(result,str) else json.dumps(result,ensure_ascii=False,indent=2))
    except (RuntimeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        print('rebot-tasks: '+str(exc),file=sys.stderr);sys.exit(1)

if __name__=='__main__': main()
