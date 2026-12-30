"""Rebot capability and lifecycle adapter owned by the existing LeRobot bridge."""
import json
import math
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from .runtime.rebot_paths import resolve_paths
from .runtime.tools.owner_exit import idle_exit_pid


_HANDOFF = 'HOLD handoff required for running motors'
_FEEDBACK_RESTORED = 'Motor feedback restored; powered joints have no verified HOLD handoff'


def _matching_handoff(saved, data, born, failed, expected_fault, expected_errors):
    # The inhibited reader archived a transport fault during this exact launch.
    from .runtime.src.rebot_vr_mock.rebot_vr_mock.link_recovery import retained_feedback_gap

    history = saved['last_link_recovery']
    first = history['first_fault_timing']
    errors = history['side_errors']
    return (history['phase'] == 'feedback_restored'
            and (expected_fault is None or expected_fault == history['fault'])
            and (expected_errors is None or expected_errors == errors)
            and all(data['last_link_recovery'][k] == history[k] for k in ('phase','fault','recovered_at'))
            and born <= history['recovered_at'] <= saved['timestamp'] <= failed
            and data['first_fault_timing'] == {} and data['side_errors'] == {}
            and retained_feedback_gap(history['fault'], first, errors)
            and all(0 < row['timestamp'] < born for row in first.values()))


def _session_command(args):
    """Keep long-lived hardware and vision children out of the web service cgroup."""
    try:
        unit = Path(Path("/proc/self/cgroup").read_text().strip()).name.lower()
    except OSError:
        return args
    if not (unit.startswith("ax4lab") and unit.endswith(".service")):
        return args
    # Scope mode preserves cwd, environment, exit status and the lifecycle CLI's lock.
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect",
            "--description=Rebot manipulation session", *args]


class RebotProvider:
    def __init__(self, config=None, paths=None):
        self.config = config
        self._paths = paths

    @property
    def paths(self):
        # Re-read the atomic local profile after offline activation/rollback.
        return self._paths or resolve_paths()

    def isaac_resources(self):
        """Use the same local Isaac installation as the dual-arm scene viewer."""
        paths = self.paths
        try:
            settings = json.loads((paths.workcell_state_root / 'connections.json').read_text())
        except (OSError, ValueError):
            settings = {}
        sim = Path(settings.get('isaac_root') or Path.home() / 'IsaacSim').expanduser()
        executable = getattr(self.config, 'isaac_sim_python', '') or sim / 'python.sh'
        lab = getattr(self.config, 'isaac_lab_path', '') or Path.home() / 'IsaacLab'
        stage = paths.workcell_root / 'exports/isaac/workcell.usda'
        return {'isaac_sim_python': str(executable) if Path(executable).is_file() else '',
                'isaac_lab_path': str(lab) if Path(lab).is_dir() else '',
                'stage_path': str(stage) if stage.is_file() else ''}

    def export_isaac_lab(self, snapshot):
        """Build a versioned stage from one world snapshot, without launching Kit."""
        paths = self.paths
        resources = self.isaac_resources()
        python = resources['isaac_sim_python']
        script = paths.runtime_root / 'integrations/ax4lab/isaac_lab_workcell.py'
        if not python or not script.is_file():
            raise ValueError('Configure Isaac Sim Python and install the B601 workcell integration.')
        revision, beds = snapshot['revision'], snapshot.get('bed_revision', 0)
        output = paths.runtime_root / '.runtime/workcell-scene/lab'
        stage = output / f'workcell-r{revision}-b{beds}.usda'
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'scene.json'
            source.write_text(json.dumps(snapshot))
            result = subprocess.run(
                [python, str(script), '--scene-url', source.as_uri(), '--virtual-lab', str(paths.workcell_root),
                 '--output', str(output), '--export-only'], cwd=paths.runtime_root, capture_output=True,
                text=True, timeout=90, env={k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')})
        if result.returncode or not stage.is_file():
            raise ValueError('Isaac Lab export failed. ' + (result.stderr or result.stdout)[-500:])
        return {**resources, 'stage_path': str(stage), 'revision': revision, 'bed_revision': beds}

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
                'skills':'/api/manipulation/skills', 'skills_ui':'/manipulation/tasks/physical-skills.js',
                'runs':'/api/manipulation/runs',
                'service_action':'/api/manipulation/services/{id}/{action}',
                'can':'/api/manipulation/can', 'can_on':'/api/manipulation/can/on',
                'cameras':'/api/manipulation/grasp/cameras', 'models':'/api/manipulation/grasp/models/status',
                'stls':'/api/manipulation/grasp/stls', 'recovery':'/api/manipulation/mtc/recovery',
                'workcell':'/api/manipulation/workcell/scene', 'beds':'/api/manipulation/workcell/beds',
                'isaac_lab':'/api/manipulation/workcell/isaac-lab',
            },
            'services': [
                {'id':'planning','label':'MoveIt / RViz','actions':['start','stop','status','rviz']},
                {'id':'tasks','label':'Task console','actions':['start','stop','status']},
                {'id':'vision','label':'Vision workers','actions':['start','stop','status']},
                {'id':'workcell','label':'Workcell service','actions':['start','stop','status']},
                {'id':'isaac','label':'Isaac Sim','actions':['start','stop','status']},
            ],
            'source_available': (root / 'tools/planning.py').is_file(),
            'task_ui_available': (root / 'console/web/dist/index.html').is_file(),
        }

    def can_status(self) -> dict:
        from .runtime.tools import rs_can
        paths = self.paths
        return rs_can.status(paths.runtime_root, state=paths.state_root)

    def can_save(self, pair: dict) -> dict:
        from .runtime.tools import rs_can
        paths = self.paths
        return rs_can.save_pair(paths.runtime_root, paths.state_root, pair)

    def can_on(self) -> dict:
        from .runtime.tools import rs_can
        paths = self.paths
        return rs_can.ensure_up(paths.runtime_root, paths.state_root)

    def service_status(self) -> dict:
        return self._service_status()

    def _service_status(self, *, planning_status=None) -> dict:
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
                # The console's unscoped status omits the execution environment.
                source = Request(url, headers={'X-AX4LAB-Target': 'physical'}) if name == 'tasks' else url
                with urlopen(source, timeout=1.5) as response:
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
        restore_pid = idle_exit_pid(snapshot, lifecycle)
        if restore_pid is not None:
            # A final shutdown sample may still be within the heartbeat TTL.
            controller.update(connected=False, state='stale', restore_owner_pid=restore_pid)
        elif (lifecycle.get('phase') == 'ready' and snapshot.get('planning_support')
              and (controller['state'] == 'stale' or snapshot.get('controller_running') is False)
              and type(snapshot.get('pid')) is int and snapshot['pid'] > 1
              and Path('/proc', str(snapshot['pid'])).exists()):
            # A delayed heartbeat from a live process is not a second startup.
            controller.update(connected=False, state='stale', feedback_pending=True)
        elif controller['connected']:
            controller.update(enabled=snapshot.get('enabled'), input_source=snapshot.get('input_source'),
                              state='enabled' if snapshot.get('enabled') else 'disabled')
            if snapshot.get('off_unconfirmed'):
                controller.update(state='off_unconfirmed', off_unconfirmed=snapshot['off_unconfirmed'])
            # HardwareSink reports both arms even when TeachingMode.engaged is false.
            # IDLE and teaching HOLD are stationary. The controller stop latch is separate.
            teaching = snapshot.get('teaching', False)
            if isinstance(teaching, dict):
                teaching = set(teaching) != {'left', 'right'} or any(
                    not isinstance(arm, dict) or arm.get('phase') not in ('IDLE', 'HOLD') for arm in teaching.values())
            controller['interrupted'] = teaching is not False or any(snapshot.get(k) for k in
                ('fault', 'released_sides', 'off_unconfirmed', 'hold_requested', 'teaching_rearm')) or bool(
                    (snapshot.get('recovery') or {}).get('busy'))
        # A healthy, idle joint owner can outlive the ROS container. A pending
        # scene revision alone never warrants starting another planner.
        if (controller['connected'] and controller.get('enabled') and not controller.get('interrupted')
                and snapshot.get('planning_support') and snapshot.get('controller_running')
                and not services["planning"]["connected"] and lifecycle.get("phase") not in
                ("starting", "starting_services", "stopping")):
            try:
                running = subprocess.run(["docker", "inspect", "rebot-planning", "--format", "{{.State.Running}}"],
                                         capture_output=True, text=True, timeout=2, check=True)
                if running.stdout.strip() == "false":
                    services["planning"]["container_running"] = False
            except (OSError, subprocess.SubprocessError):
                pass
        services['controller'] = controller
        services['vision'], worker = heartbeat(base / 'grasp-search/status.json')
        if services['vision']['connected']:
            services['vision']['busy'] = bool(worker.get('busy') or worker.get('recovery_required'))
        if (controller['connected'] and controller.get('enabled') is False
                and all(not services[k]['connected'] for k in ('tasks', 'workcell', 'vision', 'planning'))
                and self._measured_reader(snapshot, lifecycle, planning_status)):
            # The controller remains disabled and interrupted until a separate
            # reviewed planning start succeeds. No motion or torque authority.
            controller['measured_start_pending'] = True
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

    @staticmethod
    def _reader_start(pid):
        """Wall-clock start of the observed feedback owner, never an old PID."""
        proc = Path('/proc', str(pid))
        ticks = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[19])
        args = set((proc / 'cmdline').read_bytes().split(b'\0'))
        if (not {b'--drive', b'--manual-enable', b'--preserve-planning-support'} <= args
                or args.intersection({b'--command', b'--startup-reset-if-off', b'--reconnect-fault'})):
            raise ValueError('Not a cold feedback reader')
        return time.time() - time.clock_gettime(time.CLOCK_BOOTTIME) + ticks / os.sysconf('SC_CLK_TCK')

    def _measured_reader(self, snapshot, lifecycle, info=None):
        """Verify the sole measured-position reader at an idle planning boundary."""
        from ... import owner_status
        try:
            link = snapshot.get('link_recovery') or {}
            if (link.get('phase') != 'measured_ready' or link.get('restored') is not True
                    or lifecycle.get('phase') not in ('stopped', 'startup_failed')
                    or lifecycle.get('owned') or snapshot.get('fault') != ''):
                return False
            if info is None:
                result = self.service_action('planning', 'status', {})
                if result.get('success') is not True:
                    return False
                info = json.loads(result['output'])
            pid, = info['motor_pids']
            if (type(pid) is not int or pid < 2 or snapshot['pid'] != pid
                    or info['container_running'] is not False or not 0 <= info['status_age_s'] < 1
                    or info['lifecycle'] != dict(lifecycle, owned={}) or info['link_recovery'] != link
                    or info['enabled'] is not False or info['hold_requested'] is not True
                    or any(info.get(k) for k in ('fault', 'feedback_errors', 'side_errors', 'off_unconfirmed',
                                                 'released_sides', 'control_handoff_required', 'teaching_rearm'))):
                return False
            paths = self.paths
            born = self._reader_start(pid)
            argv = (Path('/proc', str(pid)) / 'cmdline').read_bytes().split(b'\0')
            expected = {b'--input-source': b'direct',
                        b'--status-file': os.fsencode(paths.state_root / 'hardware-sink-status.json'),
                        b'--state-file': os.fsencode(paths.state_root / 'motor-control-state.json'),
                        b'--can-lock': os.fsencode(paths.state_root / 'can-owner.lock')}
            if (argv[1:3] != [b'-u', os.fsencode(paths.runtime_root / 'tools/hardware_sink.py')]
                    or not {b'--measured-start', b'--gravity-compensation'}.issubset(argv)
                    or any(argv.count(k) != 1 or argv[argv.index(k)+1] != v for k, v in expected.items())
                    or any(a.startswith((b'--command=', b'--reconnect-fault=')) for a in argv)):
                return False
            links = self.can_status()
            owner = owner_status.controller(self, links)
            data = owner_status.snapshot(self)
            saved = json.loads((paths.state_root / 'motor-control-state.json').read_bytes())
            history = saved['last_link_recovery']
            if (links['ready'] is not True or owner['owner'] != 'registered_controller'
                    or owner['controller_pid'] != data['pid'] or data['pid'] != pid
                    or owner['joint_samples'] != 14 or owner['fault'] or data['adapter_serials'] != links['pair']
                    or data['link_recovery'] != link or link['samples'] < 2
                    or not born <= link['recovered_at'] <= saved['timestamp'] <= data['timestamp']
                    or not 0 < lifecycle['timestamp'] <= link['recovered_at']
                    or any(history[k] != link[k] for k in ('phase', 'restored', 'samples', 'recovered_at'))
                    or any(data['last_link_recovery'][k] != history[k] for k in ('phase', 'fault', 'recovered_at'))
                    or any(row['fault'] != '' or row['side_errors'] != {} or row['first_fault_timing'] != {}
                           or row['released_sides'] != [] or row['off_unconfirmed'] != []
                           or row.get('link_recovery_blocked') for row in (data, saved))
                    or data.get('control_handoff_required') or data['enabled'] is not False
                    or data['input_source'] != 'direct' or data['manual_enable'] is not True
                    or data['planning_support'] is not True or data['controller_running'] is not True
                    or data['hold_requested'] is not True or data['local_trajectory'] is not False
                    or data['references'] != 0 or data['startup_reset_result'] != ''
                    or data['recovery']['busy'] is not False or data['recovery']['phase'] != 'IDLE'
                    or data['motor_fault_incident'] is not None or data['teaching_rearm'] is not False
                    or any(data[k] != {} for k in ('support_torque', 'commanded_velocity', 'last_submitted_arm_rad',
                                                   'last_accepted_reference_rad', 'local_trajectories', 'feedback_errors'))):
                return False
            for side in ('left', 'right'):
                raw = data['raw'][side]
                if (len(raw) != 7 or any(type(q) not in (int, float) or not math.isfinite(q) for q in raw)
                        or any(abs(q) > math.radians(1) for q in raw[:6])
                        or data['tracking'][side] is not False or info['tracking'][side] is not False
                        or data['teaching'][side]['phase'] not in ('IDLE', 'HOLD')):
                    return False
            current = json.loads((paths.runtime_root / '.runtime/planning/services.json').read_bytes())
            return current == lifecycle and abs(self._reader_start(pid) - born) <= 1 / os.sysconf('SC_CLK_TCK')
        except (OSError, ValueError, AttributeError, TypeError, KeyError, IndexError, OverflowError,
                RuntimeError, subprocess.SubprocessError):
            return False

    def failed_planning_start(self, *, expected_pid=None, started=None, expected_fault=None,
                              expected_errors=None, expected_message=None):
        """Confirm a stopped launch with its inhibited reader still online.

        No movement, service launch or recovery. Existing reservations require
        an explicit reader identity. New MAN calls require the pre-launch fault.
        """
        from ... import owner_status
        if expected_pid is None and (started is None or not expected_fault):
            return None
        try:
            status = self.service_action('planning', 'status', {})
            if status.get('success') is not True:
                return None
            info = json.loads(status['output'])
            pid, = info['motor_pids']
            life = info['lifecycle']
            fault = info['fault']
            if (type(pid) is not int or pid < 2 or (expected_pid is not None and pid != expected_pid)
                    or info['container_running'] is not False or info['enabled'] is not False
                    or not 0 <= info['status_age_s'] < 1 or life['phase'] != 'startup_failed'
                    or (expected_message is not None and life['error'] != expected_message)):
                return None
            born = self._reader_start(pid)
            data = owner_status.snapshot(self)
            saved = json.loads((self.paths.state_root / 'motor-control-state.json').read_bytes())
            owner = owner_status.controller(self, self.can_status())
            if (owner.get('owner') != 'registered_controller' or owner['controller_pid'] != pid
                    or owner['joint_samples'] != 14 or data['pid'] != pid
                    or not born <= life['timestamp'] <= time.time()
                    or (started is not None and born < started - 1 / os.sysconf('SC_CLK_TCK'))
                    or data['fault'] != fault or saved['fault'] != fault
                    or saved['side_errors'] != data['side_errors'] or data['side_errors'] != info['side_errors']
                    or saved['first_fault_timing'] != data['first_fault_timing']
                    or data['enabled'] is not False or data['manual_enable'] is not True
                    or data['planning_support'] is not True or data['tracking'] != {'left':False,'right':False}
                    or data['recovery']['busy'] is not False or data['recovery']['phase'] != 'IDLE'
                    or data['motor_fault_incident'] is not None or data['local_trajectory'] is not False
                    or data['references'] != 0 or data['startup_reset_result'] != ''
                    or any(data[k] != {} for k in ('support_torque','commanded_velocity','last_submitted_arm_rad',
                                                  'last_accepted_reference_rad','local_trajectories','feedback_errors'))):
                return None
            message = life['error']
            current = owner_status.link_progress(data)
            handoff = current and current.get('phase') == 'handoff_required' and current.get('restored') is True
            if fault == _HANDOFF:
                if (message != _HANDOFF or not handoff
                        or not _matching_handoff(saved, data, born, life['timestamp'], expected_fault, expected_errors)):
                    return None
            elif (not saved['timestamp'] < born
                    or message != 'Existing motor fault retained: ' + fault
                    or (expected_fault is not None and fault != expected_fault)
                    or not re.fullmatch(r'(left|right): Motor [1-7] on can[0-9]+: no fresh mode 2 status', fault)):
                return None
            if handoff:
                message = _FEEDBACK_RESTORED
            return dict(success=False, service='planning', outcome='startup_failed',
                        failure_code='RS_PLANNING_STARTUP_REJECTED', message=message,
                        startup_failure=dict(controller_pid=pid, owner_started=born, failed_at=life['timestamp'],
                                             feedback_only=True, container_running=False))
        except (OSError, KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError,
                RuntimeError, subprocess.SubprocessError):
            return None

    def prepare_service(self, service_id: str) -> dict:
        """Start absent services without resetting or replacing a running owner."""
        if service_id not in ('planning', 'tasks', 'vision', 'workcell'):
            raise ValueError('Unsupported RS preparation')
        options = {'mode': 'planning', 'auto_reset_errors': False}
        if service_id == 'planning':
            result = self.service_action('planning', 'status', {})
            # A status lookup cannot dispatch motion. Release the manual
            # reservation even when a second startup won the race.
            try:
                info = json.loads(result['output']) if result.get('success') else {}
            except (KeyError, ValueError, TypeError):
                info = {}
            if not isinstance(info, dict):
                info = {}
            owners = info.get('motor_pids')
            age = info.get('status_age_s')
            resume_session = (info.get("container_running") is False and isinstance(owners, list)
                              and len(owners) == 1 and info.get("enabled") is True
                              and isinstance(age, (int, float)) and 0 <= age < 1
                              and not any(info.get(k) for k in ("hold_requested", "fault", "feedback_errors",
                                                                  "side_errors", "teaching_rearm"))
                              and info.get("tracking") == {"left": False, "right": False})
            measured = (info.get('enabled') is False and isinstance(info.get('link_recovery'), dict)
                        and info['link_recovery'].get('phase') == 'measured_ready'
                        and isinstance(age, (int, float)) and 0 <= age < 1)
            if measured:
                # Recheck after the robot queue and workcell reservation, independently
                # of any earlier service snapshot. Keep reset disabled and use the
                # ordinary planning CLI's exclusive, measured startup.
                try:
                    fresh = self._service_status(planning_status=info)['services']['controller']
                    resume_session = fresh.get('measured_start_pending') is True
                except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                    resume_session = False
            if (owners != [] or measured) and not resume_session:
                return dict(success=False, service=service_id, not_dispatched=True,
                            message='Cannot establish exclusive planning startup')
            if info.get('container_running') is not False:
                pid = info.get('restore_owner_pid')
                if info.get('container_running') is not True or type(pid) is not int or pid <= 1:
                    return dict(success=False, service=service_id, not_dispatched=True,
                                message='Cannot establish an idle planning session')
                options['restore_owner_pid'] = pid
            options['headless'] = True
        elif service_id == "vision":
            # Match the session choice used by the planning launcher.
            try:
                last = json.loads((self.paths.runtime_root / ".runtime/grasp-search/status.json").read_text())
            except (OSError, ValueError):
                last = {}
            if isinstance(last, dict):
                if last.get("arm") in ("left", "right"):
                    options["arm"] = last["arm"]
                if last.get("grasp_backend") in ("graspnet", "yolo_obb", "yolo_foundationpose"):
                    options["grasp_backend"] = last["grasp_backend"]
        started = time.time()
        result = self.service_action(service_id, 'start', options)
        if result.get('failure_code') == 'RS_FEEDBACK_ONLY':
            return result
        if result.get('not_dispatched') is True:
            return {'success':False, 'service':service_id, 'not_dispatched':True, 'message':result['message']}
        if (service_id == 'planning' and result.get('success') is False and result.get('returncode') == 1
                and result.get('outcome') != 'unknown' and owners == [] and info.get('container_running') is False
                and info.get('fault')):
            tail = str(result.get('output', '')).strip().splitlines()[-1:]
            if tail == ['rebot-planning: ' + _HANDOFF]:
                message = _HANDOFF
            elif tail == ['rebot-planning: Existing motor fault retained: ' + str(info['fault'])]:
                message = 'Existing motor fault retained: ' + str(info['fault'])
            else:
                return {'success':False, 'service':service_id}
            proof = self.failed_planning_start(started=started, expected_fault=info['fault'],
                                               expected_errors=info.get('side_errors'), expected_message=message)
            if proof:
                return proof
        return {'success': result.get('success') is True, 'service': service_id}

    def service_action(self, service_id: str, action: str, payload: dict) -> dict:
        catalog = {item['id']:item for item in self.capabilities()['services']}
        if service_id not in catalog or action not in catalog[service_id]['actions']:
            raise ValueError('Unsupported Rebot service action')
        root=self.paths.runtime_root
        script = {'planning':root/'tools/planning.py', 'tasks':root/'console/rebot-tasks',
                  'vision':root/'tools/grasp_search_cli.py', 'workcell':self.paths.workcell_root/'scene_cli.py',
                  'isaac':self.paths.workcell_root/'scene_cli.py'}[service_id]
        # The scene owner has separate commands for the viewer and the workcell.
        command = {'start': 'isaac', 'stop': 'isaac-stop', 'status': 'status'}[action] if service_id == 'isaac' else action
        # Host lifecycle scripts use ROS and Linux process APIs independent of the ML environment.
        host = Path('/usr/bin/python3')
        args=[str(host) if host.is_file() else sys.executable,str(script),command]
        if service_id == 'planning' and action == 'start' and payload.get('auto_reset_errors') is False:
            args += ['--no-auto-reset-errors']
        if service_id == 'planning' and action == 'start' and payload.get('headless') is True:
            args += ['--headless']
            if payload.get('restore_owner_pid') is not None:
                args += ['--restore-owner-pid', str(payload['restore_owner_pid'])]
        if service_id=='tasks' and action=='start':
            mode=payload.get('mode','planning')
            if mode not in ('planning','simulation'):raise ValueError('Unknown task console mode')
            args += ['--mode',mode]
        if service_id=='vision' and payload.get('arm'):
            if payload['arm'] not in ('left','right'):raise ValueError('Unknown arm')
            args += ['--arm',payload['arm']]
        if service_id == "vision" and action == "start" and payload.get("grasp_backend") in (
                "graspnet", "yolo_obb", "yolo_foundationpose"):
            args += ["--grasp-backend", payload["grasp_backend"]]
        if action == "start" and service_id in {"planning", "vision", "tasks", "workcell", "isaac"}:
            args = _session_command(args)
        env=os.environ.copy()
        env['PYTHONPATH']=str(root)+os.pathsep+env.get('PYTHONPATH','')
        started = time.time()
        try:
            run=subprocess.run(args,cwd=root,env=env,capture_output=True,text=True,timeout=320)
        except subprocess.TimeoutExpired:
            return {'success':False,'service':service_id,'action':action,'outcome':'unknown',
                    'message':'Lifecycle acknowledgement timed out; inspect service status before retrying.'}
        # The planning CLI holds the lifecycle lock while it confirms both
        # drives are off. This is a failed start, not a no-dispatch claim.
        if service_id == 'planning' and action == 'start' and run.returncode == 3:
            tail = run.stderr.splitlines()[-1:]
            if tail and tail[0].startswith('RS_FEEDBACK_ONLY: '):
                try:
                    failure = json.loads(tail[0].split(': ', 1)[1])
                except ValueError:
                    failure = None
                if (isinstance(failure, dict) and type(failure.get('pid')) is int and failure['pid'] > 1
                        and isinstance(failure.get('message'), str) and failure['message']):
                    return dict(success=False, service='planning', outcome='startup_failed',
                                failure_code='RS_FEEDBACK_ONLY', message=failure['message'],
                                startup_failure=dict(controller_pid=failure['pid'], attempt_started=started,
                                                     failed_at=time.time(), feedback_only=True, container_running=False))
        # Only this explicit pre-owner failure can conclude that no motor
        # command was sent. A generic nonzero exit or timeout is inconclusive.
        if service_id == 'planning' and action == 'start' and run.returncode == 2:
            lines = run.stderr.splitlines()
            if lines and lines[-1].startswith('RS_CAN_PRECHECK_FAILED: '):
                return {'success':False, 'service':service_id, 'action':action, 'returncode':2,
                        'not_dispatched':True, 'message':lines[-1].split(': ', 1)[1][:500]}
        return {'success':run.returncode==0,'service':service_id,'action':action,
                'returncode':run.returncode,'output':(run.stdout+run.stderr)[-8000:]}
