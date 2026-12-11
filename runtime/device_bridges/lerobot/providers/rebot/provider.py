"""Rebot capability and lifecycle adapter owned by the existing LeRobot bridge."""
import json
import os
from pathlib import Path
import subprocess
import sys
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
        result = {}
        for name, url in [('tasks','http://127.0.0.1:8787/api/status'),
                          ('workcell','http://127.0.0.1:8795/api/layout')]:
            try:
                with urlopen(url, timeout=1.5) as response:
                    data = json.load(response)
                result[name] = {'connected':True, 'status':data}
                if name == 'tasks':
                    result['planning'] = {'connected': bool(data.get('backend', {}).get('connected')),
                                          'status': data.get('backend', {})}
            except (OSError, URLError, ValueError) as exc:
                result[name] = {'connected':False, 'error':str(exc)}
        result.setdefault('planning', {'connected': False, 'state': 'unavailable'})
        for name, file in [('vision', self.paths.runtime_root / '.runtime/grasp-search/status.json')]:
            try:
                data=json.loads(file.read_text())
                import time
                stamp=data.get('timestamp', 0)
                result[name]={'connected':isinstance(stamp,(float,int)) and 0 <= time.time()-stamp < 5,
                              'timestamp':stamp, 'state':data.get('state',data.get('mode','unknown'))}
            except (OSError, ValueError):
                result[name]={'connected':False, 'state':'unavailable'}
        return {'services':result}

    def service_action(self, service_id: str, action: str, payload: dict) -> dict:
        catalog = {item['id']:item for item in self.capabilities()['services']}
        if service_id not in catalog or action not in catalog[service_id]['actions']:
            raise ValueError('Unsupported Rebot service action')
        root=self.paths.runtime_root
        script = {'planning':root/'tools/planning.py', 'tasks':root/'console/rebot-tasks',
                  'vision':root/'tools/grasp_search_cli.py', 'workcell':self.paths.workcell_root/'scene_cli.py'}[service_id]
        args=[sys.executable,str(script),action]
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
