"""Rebot capability and lifecycle adapter owned by the existing LeRobot bridge."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
from .runtime.rebot_paths import resolve_paths


class RebotProvider:
    def __init__(self, config=None, paths=None):
        self.config = config
        self._paths = paths

    @property
    def paths(self):
        # Re-read the atomic local profile after offline activation/rollback.
        return self._paths or resolve_paths()

    def capabilities(self) -> dict:
        root = self.paths.runtime_root
        return {
            'schema': 'ax4lab.manipulation.capabilities.v1',
            'module_id': 'lerobot', 'runtime_bridge_id': 'lerobot_bridge',
            'label': 'Manipulation Bridge', 'contract_version': '1.0.0',
            'api': '/api/manipulation',
            'workspaces': [
                {'id':'lerobot','label':'LeRobot workflows','url':'/lerobot'},
                {'id':'tasks','label':'Tasks / MTC','url':'/manipulation/tasks/'},
                {'id':'vision','label':'Vision / Grasp / STL','url':'/manipulation/tasks/#grasp-stls'},
                {'id':'workcell','label':'Virtual Lab / Workcell','url':'/static/virtual-lab.html'},
            ],
            'endpoints': {
                'status':'/api/manipulation/status', 'services':'/api/manipulation/services',
                'tasks':'/api/manipulation/tasks', 'receipts':'/api/manipulation/receipts',
                'service_action':'/api/manipulation/services/{id}/{action}',
                'cameras':'/api/manipulation/grasp/cameras', 'models':'/api/manipulation/grasp/models/status',
                'stls':'/api/manipulation/grasp/stls', 'recovery':'/api/manipulation/mtc/recovery',
                'workcell':'/api/manipulation/workcell/scene', 'beds':'/api/manipulation/workcell/beds',
            },
            'services': [
                {'id':'planning','label':'MoveIt / RViz','actions':['start','stop','status','rviz']},
                {'id':'tasks','label':'Task console','actions':['start','stop','status']},
                {'id':'vision','label':'Vision workers','actions':['start','stop','status']},
                {'id':'workcell','label':'Workcell service','actions':['start','stop','status']},
            ],
            'source_available': (root / 'tools/planning.py').is_file(),
            'task_ui_available': (root / 'console/web/dist/index.html').is_file(),
        }

    def service_status(self) -> dict:
        paths = self.paths
        base = paths.runtime_root / '.runtime'
        services = {}

        def read(path):
            try:
                obj = json.loads(path.read_text())
                return obj if isinstance(obj, dict) else {}
            except (OSError, ValueError):
                return {}

        def heartbeat(path, ttl=5):
            item = read(path)
            stamp = item.get('timestamp')
            fresh = isinstance(stamp, (int, float)) and 0 <= time.time() - stamp < ttl
            state = item.get('phase') or item.get('state') or item.get('mode') or 'unknown'
            return {'connected': fresh, 'state': state if fresh else 'stale' if stamp else 'unavailable',
                    'timestamp': stamp, 'last_state': state}, item

        for name, url in [('tasks', 'http://127.0.0.1:8787/api/status'),
                          ('workcell', 'http://127.0.0.1:8795/api/layout')]:
            try:
                with urlopen(url, timeout=1.5) as response:
                    data = json.load(response)
                services[name] = {'connected': True, 'status': data}
            except (OSError, URLError, ValueError) as exc:
                services[name] = {'connected': False, 'state': 'offline', 'error': str(exc)}

        layout = services['workcell'].get('status', {}).get('layout', {})
        for name, connector in [('planning', 'moveit'), ('isaac', 'isaac')]:
            result, item = heartbeat(base / 'workcell-scene' / f'{connector}-status.json')
            result['connected'] &= result['state'] in ('connected', 'pending')
            result['source'] = f'{connector}-scene'
            for key in ('revision', 'bed_revision'):
                result[key] = item.get(key)
                result[key + '_current'] = (result['connected'] and layout.get(key) is not None
                                            and layout[key] == item.get(key))
            services[name] = result
        lifecycle = read(base / 'planning/services.json')
        services['planning']['lifecycle'] = {key: lifecycle.get(key) for key in ('phase', 'error', 'timestamp')}
        controller, snapshot = heartbeat(paths.state_root / 'hardware-sink-status.json', ttl=1)
        if controller['connected']:
            controller.update(enabled=snapshot.get('enabled'), input_source=snapshot.get('input_source'),
                              state='enabled' if snapshot.get('enabled') else 'disabled')
            controller['interrupted'] = any(snapshot.get(k) for k in
                ('fault', 'released_sides', 'hold_requested', 'teaching', 'teaching_rearm')) or bool(
                    (snapshot.get('recovery') or {}).get('busy'))
        services['controller'] = controller
        services['vision'], worker = heartbeat(base / 'grasp-search/status.json')
        if services['vision']['connected']:
            services['vision']['busy'] = bool(worker.get('busy') or worker.get('recovery_required'))
        installed = Path(__file__).resolve().parent / 'runtime'
        if not services['tasks']['connected']:
            # Display the last saved names read-only, never substitute a cached list for /tasks.
            saved = []
            for file in sorted((base / 'task-console/tasks').glob('*.json')):
                item = read(file)
                task = item.get('task')
                if isinstance(task, dict) and not item.get('archived_at'):
                    saved.append({'id': task.get('id'), 'name': task.get('name'), 'revision': item.get('revision')})
            services['tasks']['offline_index'] = saved
        return {'services': services, 'deployment': {
            'source': 'integrated' if paths.runtime_root.resolve() == installed else 'external',
            'runtime_root': str(paths.runtime_root), 'workcell_root': str(paths.workcell_root),
            'task_backend_ready': bool(services['tasks'].get('status', {}).get('backend', {}).get('ready')),
        }}

    def prepare_service(self, service_id: str) -> dict:
        """Restricted MAN operation: never reset, rearm, restart or swap a running owner."""
        if service_id not in ('planning', 'tasks', 'vision'):
            raise ValueError('Unsupported RS preparation')
        if service_id == 'planning':
            result = self.service_action('planning', 'status', {})
            info = json.loads(result['output']) if result.get('success') else {}
            if info.get('container_running') is not False or info.get('motor_pids') != []:
                raise ValueError('Cannot establish exclusive cold startup')
        result = self.service_action(service_id, 'start', {'mode': 'planning', 'auto_reset_errors': False})
        return {'success': result.get('success') is True, 'service': service_id}

    def service_action(self, service_id: str, action: str, payload: dict) -> dict:
        catalog = {item['id']:item for item in self.capabilities()['services']}
        if service_id not in catalog or action not in catalog[service_id]['actions']:
            raise ValueError('Unsupported Rebot service action')
        root=self.paths.runtime_root
        script = {'planning':root/'tools/planning.py', 'tasks':root/'console/rebot-tasks',
                  'vision':root/'tools/grasp_search_cli.py', 'workcell':self.paths.workcell_root/'scene_cli.py'}[service_id]
        # Host lifecycle scripts use ROS and Linux process APIs independent of the ML environment.
        host = Path('/usr/bin/python3')
        args=[str(host) if host.is_file() else sys.executable,str(script),action]
        if service_id == 'planning' and action == 'start' and payload.get('auto_reset_errors') is False:
            args += ['--no-auto-reset-errors']
        if service_id=='tasks' and action=='start':
            mode=payload.get('mode','planning')
            if mode not in ('planning','simulation'):raise ValueError('Unknown task console mode')
            args += ['--mode',mode]
        if service_id=='vision' and payload.get('arm'):
            if payload['arm'] not in ('left','right'):raise ValueError('Unknown arm')
            args += ['--arm',payload['arm']]
        env=os.environ.copy()
        env['PYTHONPATH']=str(root)+os.pathsep+env.get('PYTHONPATH','')
        try:
            run=subprocess.run(args,cwd=root,env=env,capture_output=True,text=True,timeout=320)
        except subprocess.TimeoutExpired:
            return {'success':False,'service':service_id,'action':action,'outcome':'unknown',
                    'message':'Lifecycle acknowledgement timed out; inspect service status before retrying.'}
        return {'success':run.returncode==0,'service':service_id,'action':action,
                'returncode':run.returncode,'output':(run.stdout+run.stderr)[-8000:]}
