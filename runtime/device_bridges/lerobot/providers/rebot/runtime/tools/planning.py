#!/usr/bin/env python3
"""Manage this workstation's physical MoveIt session, preserving motor HOLD on stop."""
import argparse
from contextlib import contextmanager
import fcntl
import math
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
import shlex
import shutil
import signal
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if __package__:
    from . import rs_can
    from .owner_exit import idle_exit_pid
else:
    from tools import rs_can
    from tools.owner_exit import idle_exit_pid
RUNTIME=_rebot_paths.state_root
NAME='rebot-planning'
STATUS=RUNTIME/'hardware-sink-status.json'
LOG=RUNTIME/'planning-motor.log'


def run(args,timeout=45):
    result=subprocess.run([str(x) for x in args],text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout)
    if result.returncode:raise RuntimeError(result.stdout.strip() or f'Command failed: {args[0]}')
    return result.stdout.strip()


def ros_command(args):
    script='source /opt/ros/jazzy/setup.bash\nexport ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST\n'
    script+='export PYTHONPATH='+shlex.quote(str(ROOT/'src/rebot_vr_mock'))+':${PYTHONPATH:-}\n'
    return ['bash','-c',script+'exec '+shlex.join([str(x) for x in args])]


def owner_command(startup_reset=False):
    return [str(RUNTIME/'venv/bin/python'),'-u',str(ROOT/'tools/hardware_sink.py'),
        '--drive','--manual-enable','--input-source','direct','--status-file',str(STATUS),
        '--state-file',str(RUNTIME/'motor-control-state.json'),'--can-lock',str(RUNTIME/'can-owner.lock'),
        '--command-interpolation','linear','--command-interpolation-duration-s',str(1/30),
        '--gripper-damping','0.75','--gripper-moving-torque-limit','3.5','--gripper-holding-torque-limit','1.0',
        '--preserve-planning-support','--gravity-compensation','--measured-start',
        '--isolated-telemetry','--gravity-ipc-address','rebot-planning-gravity-73'] + (['--startup-reset-if-off'] if startup_reset else [])


def wait_for(predicate,seconds=15):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        result=predicate()
        if result:return result
        time.sleep(.1)
    raise RuntimeError('Timed out waiting for planning lifecycle transition; inspect status/logs')


@contextmanager
def lifecycle_lock():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with (RUNTIME/'planning-cli.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class CanPrecheckFailed(RuntimeError):
    """No planning command was dispatched by this start."""


class FeedbackOnlyStart(RuntimeError):
    """Startup stopped at the inhibited reader, before MoveIt or arming."""

    def __init__(self, message, pid):
        super().__init__(message)
        self.pid = pid


def in_ax4lab_service():
    try:
        unit=Path(Path('/proc/self/cgroup').read_text().strip()).name.lower()
        return unit.startswith('ax4lab') and unit.endswith('.service')
    except OSError:
        return False


class Manager:
    headless=False
    auto_reset_errors=True
    separate_owner_scope=False
    def owners(self):
        owners=[]
        for proc in Path('/proc').glob('[0-9]*'):
            try:
                args=(proc/'cmdline').read_bytes().decode().split('\0')
                candidates=[x for x in args if x.endswith('/hardware_sink.py')]
                if not candidates:continue
                target=(proc/'cwd').resolve()/candidates[0]
                if target.resolve()!=ROOT/'tools/hardware_sink.py':continue
                if '--command' in args or '--preserve-planning-support' not in args:
                    raise RuntimeError('CAN is used by a non-planning session; stop that session first')
                owners.append(int(proc.name))
            except (FileNotFoundError,PermissionError,ProcessLookupError):continue
        return owners

    def container_running(self):
        return run(['docker','inspect',NAME,'--format','{{.State.Running}}'])=='true'

    def state(self,fresh=False):
        s=json.loads(STATUS.read_text()) if STATUS.exists() else {}
        if fresh and (not s or not 0<=time.time()-s['timestamp']<1):raise RuntimeError('Motor status is stale')
        return s

    def service(self,op,arm='both'):
        if op=='ready':
            # controller_manager_msgs belongs to the installed planning image,
            # not the lightweight host ROS used by hardware lifecycle commands.
            text=run(['docker','exec',NAME,'bash','-c',
                'source /workspace/install/setup.bash; exec /usr/bin/python3 /workspace/tools/planning_ros.py ready'])
        else:text=run(ros_command(['/usr/bin/python3',ROOT/'tools/planning_ros.py',op,'--arm',arm]))
        print(text,flush=True)
        return time.time()

    def wait_startup_feedback(self,acknowledged,*,reset=False):
        # The owner publishes every 250 ms. Ignore the old gravity-ready flag
        # and any stale pre-reset fault until the new state has been published.
        def updated():
            state=self.state(False)
            if not state or (acknowledged is not None and state.get('timestamp',0)<=acknowledged):
                return None
            if reset:return state if not state.get('fault') else None
            self.check_feedback_errors(state)
            return state if state.get('gravity_ready') else None
        return wait_for(updated,3 if reset else 15)

    def wait_idle(self):
        wait_for(lambda:self.state(True).get('hold_requested') and not any(self.state(True).get('tracking',{}).values()))

    def stop_owner(self,pid):
        if pid not in self.owners():raise RuntimeError('Owner changed before stop')
        os.kill(pid,signal.SIGINT)
        wait_for(lambda:pid not in self.owners(),20)

    def save_snapshot(self):
        path=RUNTIME/'motor-hold-targets.json'
        saved=json.loads(path.read_text())
        state=self.state(True)
        # Saved acknowledged target/torque is preserved; never replace with sagged measured q.
        if state.get('fault') or set(saved.get('arms',{}))!={'left','right'}:
            print('No complete healthy HOLD snapshot; existing motor fault/OFF state remains recorded.',flush=True)
            return
        target=ROOT/'.runtime/planning/recovery-hold.json'
        target.write_text(json.dumps(dict(arms=saved['arms'],timestamp=saved['timestamp'],status=state),indent=2))

    def stop_container(self):
        if self.container_running():print(run(['docker','stop','-t','20',NAME]),flush=True)

    def lifecycle_status(self, phase, **details):
        from planning_services import update_state
        try:update_state(ROOT,phase=phase,**details)
        except (OSError,ValueError,RuntimeError) as exc:
            print(f'Planning lifecycle status could not be saved: {exc}',file=sys.stderr,flush=True)

    def stop_auxiliary(self):
        from planning_services import stop_services
        errors=stop_services(ROOT,model_refresh=getattr(self,'_model_refreshing',False))
        if errors:raise RuntimeError('Planning cleanup incomplete; HOLD/graph retained: '+'; '.join(errors))

    def stop(self):
        self.lifecycle_status('stopping')
        try:self._stop()
        except Exception as exc:
            self.lifecycle_status('cleanup_failed',error=str(exc));raise
        self.lifecycle_status('stopped',error='')

    def _stop(self):
        owners=self.owners()
        if len(owners)>1:raise RuntimeError('Multiple planning motor owners; refusing ambiguous shutdown')
        if owners:
            self.service('hold');self.wait_idle()
        self.stop_auxiliary()
        if owners:
            self.stop_owner(owners[0])
            # Closing the owner saves the latest acknowledged MIT support first.
            self.save_snapshot()
        self.stop_container()
        print('Stopped planning; CAN closed; no torque OFF sent.',flush=True)

    def _spawn_owner(self, args):
        # The hardware owner itself acquires the exclusive CAN lock.
        command = ros_command(args)
        if self.separate_owner_scope or in_ax4lab_service():
            # Both RViz and AX4LAB can reconnect the owner in-process.
            # A service restart must not kill that independent CAN session.
            command = ['systemd-run', '--user', '--scope', '--quiet', '--collect',
                       '--description=Rebot planning motor owner', *command]
        with LOG.open('a') as out:
            return subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)

    def reconnect_feedback(self, previous_pid, guard):
        """Reconnect a faulted planning session under lifecycle_lock. Never arm here."""
        self.reconnect_attempted = False
        if self.owners() or not self.container_running() or self.separate_owner_scope:
            raise RuntimeError('Expected the original planning container without a motor owner')
        guard()
        old = self.state()
        links = rs_can.status(ROOT, state=RUNTIME, owner=old)
        saved = json.loads((RUNTIME/'motor-control-state.json').read_bytes())
        recovery = saved['motor_recovery']
        sides = {'left', 'right'}
        if (not links['ready'] or old['adapter_serials'] != links['pair']
                or old['side_schema'] != saved['side_schema'] or old['side_schema'] != rs_can.identity.SIDE_SCHEMA
                or old['pid'] != previous_pid or previous_pid <= 1 or Path('/proc',str(previous_pid)).exists()
                or old['controller_running'] is not False or old['planning_support'] is not True
                or old['manual_enable'] is not True or old['hold_requested'] is not True
                or old['local_trajectory'] is not False or old['local_trajectories'] or old['raw']
                or not old['fault'] or saved['fault'] != old['fault'] or saved['side_errors'] != old['side_errors']
                or recovery['incident'] is not None or recovery['status']['busy'] or recovery['status']['phase'] != 'IDLE'
                or old['recovery']['busy'] or old['recovery']['phase'] != 'IDLE'
                or any(old['tracking'][k] is not False or old['teaching'][k]['phase'] != 'HOLD'
                       or not old['feedback_errors'].get(k) for k in sides)):
            raise RuntimeError('Disconnected owner or fault changed')
        guard()
        if self.owners() or self.state() != old or not self.container_running():
            raise RuntimeError('Planning session changed before reconnect')
        started = time.time()
        self.reconnect_attempted = True
        child = self._spawn_owner(owner_command(startup_reset=False) + ['--reconnect-fault',old['fault']])
        def feedback():
            if child.poll() is not None:
                raise RuntimeError('Feedback owner exited; see '+str(LOG))
            status = self.state()
            if status.get('timestamp',0) <= started or not 0 <= time.time()-status['timestamp'] < 0.7:
                return False
            if (status['pid'] != child.pid or status['controller_running'] is not True
                    or status['fault'] != old['fault'] or status['adapter_serials'] != links['pair']
                    or status['manual_enable'] is not True or status['enabled'] is not False
                    or status['startup_reset_result'] or status['hold_requested'] is not True
                    or any(status['tracking'][k] is not False for k in sides)):
                raise RuntimeError('Unexpected controller or incomplete feedback')
            # Sensor conversion can fail even after a verified controller connection.
            # Propagate the failure. This receipt never means the robot is ready.
            if status['feedback_errors']:
                return status
            for side in sides:
                q = status['raw'].get(side,[])
                if len(q) != 7 or not all(type(x) in (int,float) and math.isfinite(x) for x in q):
                    return False
            return status
        result = wait_for(feedback,20)
        if self.owners() != [child.pid]:
            raise RuntimeError('Controller identity changed')
        return result

    def settle_feedback(self, state):
        """Use an in-progress owner recovery first. Never reset a live CAN gap."""
        pid = state.get("pid")
        if not pid or not state.get("controller_running"):
            return state

        def pending(sample):
            if (sample.get("motor_fault_incident") or sample.get("link_recovery_blocked")
                    or sample.get("recovery", {}).get("busy") or any(sample.get("tracking", {}).values())):
                return False
            link = sample.get("link_recovery") or {}
            if link.get("phase") in ("waiting_feedback", "confirming_hold", "confirming", "reconnected"):
                return link.get("restored") is False
            errors = sample.get("feedback_errors") or {}
            return (not sample.get("fault") and sample.get("enabled") is False and bool(errors)
                    and all(str(e).startswith("Gripper encoder turn unresolved") for e in errors.values()))

        if not pending(state):
            return state
        # Enough for the existing three-frame D405 witness at 2 Hz. Healthy
        # startup and explicit hardware faults never enter this loop.
        end = time.monotonic() + 3.
        while pending(state) and time.monotonic() < end:
            time.sleep(.1)
            state = self.state(True)
            if state.get("pid") != pid or not state.get("controller_running"):
                raise RuntimeError("Motor owner changed during feedback recovery")
        if pending(state):
            self.check_feedback_errors(state)
            raise RuntimeError("Motor owner still confirming feedback")
        return state

    def start_owner(self):
        started=time.time()
        child=self._spawn_owner(owner_command(startup_reset=self.auto_reset_errors))
        def ready():
            if child.poll() is not None:raise RuntimeError('Motor owner exited; see '+str(LOG))
            s=self.state()
            if s.get('timestamp',0)>started:
                s=self.settle_feedback(s)
                self.check_feedback_errors(s)
            return s if s.get('timestamp',0)>started and time.time()-s.get('timestamp',0)<.7 and set(s.get('raw',{}))=={'left','right'} else False
        s=wait_for(ready,20)
        if s.get('startup_reset_result'):print(s['startup_reset_result'],flush=True)
        if s.get('fault'):raise RuntimeError('Existing motor fault retained: '+s['fault'])

    @staticmethod
    def check_feedback_errors(state):
        if state.get('control_handoff_required') or (state.get('link_recovery') or {}).get('phase')=='handoff_required':
            raise RuntimeError('HOLD handoff required for running motors')
        if state.get('fault'):
            raise RuntimeError('Existing motor fault retained: '+state['fault'])
        errors=state.get('feedback_errors',{})
        if errors:
            raise RuntimeError('Motor feedback unavailable: '+
                               '; '.join(f'{side}: {message}' for side,message in errors.items())+
                               '. Resolve feedback, then retry start; the existing owner is retained.')

    def prepare_snapshot(self):
        s=self.state(True)
        # The live owner may be holding a slightly different angle under load.
        # Include both in the launch envelope, never a previous session's file.
        held=(s.get('last_submitted_arm_rad') or {}) if s.get('enabled') else {}
        snapshot={}
        for side in ('left','right'):
            target=held.get(side)
            if (side in (s.get('released_sides') or []) or not isinstance(target,(list,tuple))
                    or len(target)!=6 or not all(math.isfinite(v) for v in target)):
                target=s['raw'][side][:6]
            snapshot[side]=dict(arm=dict(target=target))
        (ROOT/'.runtime/planning/recovery-hold.json').write_text(json.dumps(dict(arms=snapshot,timestamp=time.time()),indent=2))
        # The existing container can have a fixed rviz:=true launch command.
        # Refresh this per-start preference before launching its bind-mounted file.
        marker=ROOT/'.runtime/planning/headless'
        if self.headless:marker.touch()
        else:marker.unlink(missing_ok=True)
        shutil.copy2(ROOT/'tools/physical_planning.launch.py',ROOT/'.runtime/planning/physical-planning.launch.py')
        if not (ROOT/'.runtime/planning/planning.rviz').exists():
            shutil.copy2(ROOT/'config/planning.rviz',ROOT/'.runtime/planning/planning.rviz')

    def model_status(self):
        script = (
            'source /opt/ros/jazzy/setup.bash && source /workspace/install/setup.bash && '
            'export PYTHONPATH=/workspace/src/rebot_vr_mock:${PYTHONPATH:-} && '
            'exec /usr/bin/python3 /workspace/tools/planning_ros.py model-state'
        )
        for attempt in range(2):
            try:
                output=run(['docker', 'exec', NAME, 'bash', '-c', script])
                # ROS can log discovery warnings to stderr before the JSON result.
                return json.loads(output.strip().splitlines()[-1])
            except RuntimeError as error:
                # A newly enabled owner can become visible before its retained
                # target reaches this short-lived DDS subscriber. Retry this
                # read once; never repeat torque, reset or rearm commands.
                if attempt or not str(error).strip().endswith(
                        'No fresh retained target; model not refreshed'):
                    raise
                print('Waiting for fresh retained targets; retrying planning model read once.', flush=True)

    def rearm(self):
        model=self.model_status()
        if not model['valid']:
            if not model.get('refresh_required') or getattr(self,'_model_refreshing',False):
                raise RuntimeError('Current HOLD still incompatible with planning model; leaving HOLD')
            print('Refreshing MoveIt from current retained HOLD: '+json.dumps(model.get('joints',[])),flush=True)
            self._model_refreshing=True
            try:
                # Existing lifecycle retains acknowledged target/support; never torque OFF.
                self.stop();self.start()
            finally:self._model_refreshing=False
            return
        self.service('rearm')

    def resume(self):
        """Resume physical planning after the operator has enabled both arms."""
        if len(self.owners()) != 1 or not self.container_running():
            raise RuntimeError('Planning session unavailable')
        def supported():
            state = self.settle_feedback(self.state(True))
            if (not state.get('controller_running') or not state.get('planning_support')
                    or not state.get('enabled') or state.get('released_sides') != []
                    or state.get('fault') or state.get('feedback_errors')
                    or any(state.get('tracking', {}).values()) or state.get('recovery', {}).get('busy')
                    or state.get('teaching_rearm')
                    or any(arm.get('phase') != 'HOLD' for arm in state.get('teaching', {}).values())):
                raise RuntimeError('Both arms must be enabled, healthy and idle')
            return state if state.get('gravity_ready') else None

        s = wait_for(supported, 5)
        if not s.get('hold_requested'):
            return 'Physical planning already armed'
        search_path = ROOT/'.runtime/grasp-search/status.json'
        if search_path.exists():
            search = json.loads(search_path.read_text())
            if 0 <= time.time() - search.get('timestamp', 0) < 3 and search.get('busy'):
                raise RuntimeError('MTC or grasp search is busy')
        self.auto_reset_errors = False
        self.rearm()
        return 'Physical planning armed'

    def wait_auxiliary(self):
        from grasp_search_cli import wait_search_ready
        from planning_services import scene_problem
        wait_search_ready(timeout=180.,include_tracking=True)
        problem=None
        def scene_ready():
            nonlocal problem
            problem=scene_problem(ROOT)
            return problem is None
        try:wait_for(scene_ready,30)
        except RuntimeError as exc:raise RuntimeError(problem or 'Workcell scene not ready') from exc

    def start(self, *, restore_pid=None):
        # Recheck the reviewed partial session under planning-cli.lock, before
        # overwriting its lifecycle or issuing any hardware command.
        if restore_pid is not None:
            from planning_services import read_state
            if (self.owners() or not self.container_running()
                    or idle_exit_pid(self.state(), read_state(ROOT)) != restore_pid):
                raise CanPrecheckFailed('Planning session changed before feedback recovery')
            self.auto_reset_errors = False
        self.lifecycle_status('starting',error='')
        try:self._start(restore_pid)
        except Exception as exc:
            self.lifecycle_status('startup_failed',error=str(exc));raise
        self.lifecycle_status('ready',error='')

    def check_can(self, owners):
        if len(owners)>1:raise rs_can.PrecheckRefused('Multiple planning motor owners; refusing ambiguous startup')
        owner = self.state(True) if owners else None
        if owners and owner.get('pid') != owners[0]:
            raise rs_can.PrecheckRefused('Planning owner changed; refusing startup')
        rs_can.planning_preflight(ROOT, RUNTIME, owner)

    def _start(self, restore_pid=None):
        owners=self.owners()
        if restore_pid is not None and owners:
            raise CanPrecheckFailed('Planning owner already restored')
        if restore_pid is None and not owners and self.container_running():
            raise RuntimeError('Planning container already running without owner; run stop first')
        try:
            self.check_can(owners)
        except rs_can.PrecheckRefused as exc:
            # An internal model refresh may already have sent HOLD or stopped services.
            if getattr(self, '_model_refreshing', False):
                raise
            raise CanPrecheckFailed(str(exc)) from exc
        if restore_pid is not None:
            self.start_owner()
            # Only fresh feedback from the new sole process can enter the
            # existing ready/enable/rearm path. Keep MoveIt and the task console.
            current = self.state(True)
            owners = self.owners()
            self.check_feedback_errors(current)
            if (owners != [current.get('pid')] or current.get('pid') == restore_pid
                    or set(current.get('raw', {})) != {'left', 'right'} or not self.container_running()):
                raise RuntimeError('Planning feedback owner changed during recovery')
        if owners:
            if len(owners)==1 and self.container_running():
                s=self.settle_feedback(self.state(True))
                if (not s.get('fault') or s.get('control_handoff_required')
                        or (s.get('link_recovery') or {}).get('phase')=='handoff_required'):
                    self.check_feedback_errors(s)
                if s.get('fault'):
                    if not self.auto_reset_errors:raise RuntimeError(s['fault'])
                    # Existing service reads fresh run modes for all 14 motors.
                    # Never infer OFF from saved flags or send an automatic disable.
                    try:acknowledged=self.service('reset-errors')
                    except RuntimeError as exc:
                        raise RuntimeError('Automatic reset refused; no torque OFF sent: '+str(exc)) from exc
                    s=self.wait_startup_feedback(acknowledged,reset=True)
                if not s.get('enabled') or s.get('released_sides'):
                    # Reset keeps the owner alive but removes its HOLD targets.
                    # Follow the normal enable path before asking for a target.
                    self.service('ready')
                    self.wait_startup_feedback(self.service('torque-on'))
                    self.rearm()
                else:
                    self.service('ready')
                    if s.get('hold_requested') or not self.model_status()['valid']:self.rearm()
                self.start_companions()
                print('Planning ready; existing session reused. No trajectory executed.');return
        try:
            if owners:
                s=self.settle_feedback(self.state(True))
                self.check_feedback_errors(s)
                if (s.get('pid')!=owners[0] or set(s.get('raw',{}))!={'left','right'}
                        or any(s.get('tracking',{}).values()) or s.get('recovery',{}).get('busy')):
                    raise RuntimeError('Existing motor owner is not ready/idle; no second owner started')
                print('Resuming startup with the existing motor owner.',flush=True)
            else:
                self.start_owner()
        except RuntimeError as exc:
            if str(exc).startswith('Motor feedback unavailable:') and not self.container_running():
                state=self.state(True)
                if (state.get('controller_running') and state.get('enabled') is False
                        and set(state.get('released_sides',()))=={'left','right'}
                        and state.get('off_unconfirmed')==[] and not state.get('fault')
                        and state.get('tracking')=={'left':False,'right':False}
                        and state.get('recovery',{}).get('busy') is False
                        and state.get('feedback_errors') and self.owners()==[state.get('pid')]):
                    raise FeedbackOnlyStart(str(exc),state['pid']) from exc
            raise
        self.prepare_snapshot()
        print(run(['docker','start',NAME]),flush=True)
        self.service('ready')
        self.wait_startup_feedback(self.service('torque-on'))
        self.rearm()
        self.start_companions()
        print('Ready: physical feedback, MIT HOLD and OMPL; no trajectory executed.',flush=True)

    def reconnect_tracking(self):
        if not (ROOT/'.runtime/grasp-search/tracking.enabled').is_file():
            return
        command = [sys.executable, ROOT/'tools/grasp_search_cli.py', 'track-ensure']
        if self.separate_owner_scope:
            command = ['systemd-run','--user','--scope','--quiet','--collect',
                       '--description=Rebot D555 tracking', *command]
        try:
            run(command, timeout=45)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f'D555 tracking reconnect failed: {exc}') from exc

    def prepare_repeat(self):
        if not self.container_running():raise RuntimeError('Run rebot-planning start first')
        print(run(['docker','exec',NAME,'bash','-c',
            'source /workspace/install/setup.bash; ros2 service call /mtc_repeat/prepare std_srvs/srv/Trigger "{}"'],timeout=45),flush=True)

    def stop_repeat(self):
        if not self.container_running():raise RuntimeError('Planning is not running')
        print(run(['docker','exec',NAME,'bash','-c',
            'source /workspace/install/setup.bash; ros2 service call /mtc_repeat/stop std_srvs/srv/Trigger "{}"'],timeout=10),flush=True)

    def teach(self,op,arm,name=None):
        if len(self.owners())!=1:raise RuntimeError('Run rebot-planning start first; one planning owner required')
        args=['/usr/bin/python3',ROOT/'tools/planning_ros.py',op,'--arm',arm]
        if name is not None:args+=['--name',name]
        print(run(ros_command(args)),flush=True)

    def status(self):
        s=self.state()
        running, owners = self.container_running(), self.owners()
        lifecycle = __import__('planning_services').read_state(ROOT)
        print(json.dumps(dict(container_running=running,motor_pids=owners,
            status_age_s=round(time.time()-s['timestamp'],3) if s else None,
            restore_owner_pid=idle_exit_pid(s, lifecycle) if running and not owners else None,
            lifecycle=lifecycle,
            **{k:s.get(k) for k in ('enabled','released_sides','off_unconfirmed','hold_requested','fault','control_handoff_required','link_recovery','last_link_recovery','feedback_errors','gripper_coordinates','gravity_ready','tracking','side_errors','teaching','teaching_rearm')}),indent=2))

    def logs(self):
        print(run(['docker','logs','--tail','30',NAME]))
        if LOG.exists():print('\n'.join(LOG.read_text(errors='replace').splitlines()[-25:]))
        if self.container_running():
            print(run(['docker','exec',NAME,'bash','-c','test ! -f /tmp/planning-execution.log || tail -25 /tmp/planning-execution.log']))

    def manual_command(self,op,arm):
        owners=self.owners()
        if not owners:
            if op=='torque-on':
                raise RuntimeError('Start physical planning first to restore MIT HOLD')
            if op=='reset-errors':
                from src.rebot_vr_mock.rebot_vr_mock.teleop_reset import request_reset
                result=request_reset(arm)
                if result is not None:
                    print(result)
                    return None
            self.one_shot(op,arm)
            return None
        if len(owners)!=1:
            raise RuntimeError('Multiple motor owners found')
        if op=='reset-errors':
            snapshot=self.state()
            if snapshot.get('pid')==owners[0] and snapshot.get('isolated_reset_side') in ('left','right'):
                op='reset-hold'
        self.service(op,arm)
        # The service can return before the timer publishes the transition.
        # Wait only for telemetry. A missing frame must never repeat a command.
        acknowledged=time.time()
        def updated():
            state=self.state()
            if state.get('timestamp',0)<=acknowledged:return None
            if state.get('pid')!=owners[0] or not state.get('controller_running'):
                raise RuntimeError('Motor owner changed')
            return state
        try:
            return wait_for(updated,3)
        except RuntimeError as exc:
            raise RuntimeError(f'{op} acknowledged, updated motor state unavailable: {exc}') from exc

    def torque(self,on,arm):
        state=self.manual_command('torque-on' if on else 'torque-off',arm)
        if not on:return
        self.check_feedback_errors(state)
        if state.get('released_sides') or set(state.get('support_torque',{}))!={'left','right'}:
            print('Selected arm enabled in HOLD; full planning resumes after both arms are enabled.')
        elif not state.get('hold_requested'):
            print('Torque already ON. No change to the current motion.')
        elif not self.container_running():
            print('Torque ON in HOLD. Planning container is not running.')
        else:
            try:print(self.resume())
            except RuntimeError as exc:
                raise RuntimeError(f'Torque ON acknowledged. Planning rearm incomplete: {exc}') from exc

    def one_shot(self,command,arm):
        args=owner_command()+['--command',command,'--arm',arm]
        print(run(ros_command(args)),flush=True)

    def reset_communication(self):
        # This command has no standalone motor command and no reset-errors fallback.
        owners=self.owners()
        if len(owners)!=1 or self.state(True).get('pid')!=owners[0]:
            raise RuntimeError('Communication recovery requires the active owner')
        self.service('reset-communication')

    def reset(self,arm):
        self.manual_command('reset-errors',arm)

    def start_companions(self):
        if self.headless:
            self.ensure_search()
            # This host-side rearm service normally starts with the RViz CLI.
            from planning_operator import start as start_operator
            start_operator()
        else:
            self.rviz()
        self.reconnect_tracking()
        self.wait_auxiliary()

    def ensure_search(self):
        if not self.container_running():raise RuntimeError('Run start first')
        from planning_services import ensure_services
        errors=ensure_services(ROOT)
        if errors:raise RuntimeError('Planning services incomplete: '+'; '.join(errors))
        from grasp_search_cli import process,restart_search_worker
        script=ROOT/'tools/grasp_search_cli.py'
        path=ROOT/'.runtime/grasp-search/status.json'
        previous=json.loads(path.read_text()) if path.exists() else {}
        if not process('search',str(ROOT/'tools/grasp_search.py')):
            side=previous.get('arm','right');backend=previous.get('grasp_backend','yolo_foundationpose')
            print(run([sys.executable,script,'start','--arm',side,'--grasp-backend',backend],timeout=210),flush=True)
        elif previous.get('recovery_required'):
            restart_search_worker()
            print('Recovered idle search worker; region preserved; no robot movement',flush=True)

    def show_viewer(self):
        print(run([sys.executable,ROOT/'tools/grasp_search_cli.py','rviz'],timeout=65),flush=True)

    def rviz(self):
        if not self.container_running():
            # Reopen a lost MoveIt window against the surviving feedback
            # owner. Do not run start(), enable torque, or dispatch motion.
            sample=self.state(True)
            if (not sample.get('controller_running') or self.owners()!=[sample.get('pid')]
                    or any(sample.get('tracking',{}).values()) or sample.get('local_trajectory')
                    or set(sample.get('raw',{}))!={'left','right'}):
                raise RuntimeError('Start planning first. No idle feedback owner is available.')
            self.prepare_snapshot()
            print(run(['docker','start',NAME]),flush=True)
        explicit=getattr(self,'explicit_viewer',False)
        if explicit:
            self.show_viewer()
        try:
            self.ensure_search()
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            if not explicit or not self.container_running():
                raise
            print(f'Opening RViz with limited companion services: {exc}', file=sys.stderr,flush=True)
        if not explicit:
            self.show_viewer()


def main():
    if sys.argv[1:2] == ['check-frames']:
        from check_workcell_frames import main as check_frames
        raise SystemExit(check_frames(sys.argv[2:]))
    if len(sys.argv)>1 and sys.argv[1]=='gripper-calibrate':
        from gripper_calibrate import main as calibrate
        return calibrate(sys.argv[2:])
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['start','stop','restart','status','logs','hold','resume','torque','reset-errors','reset-communication','rviz','prepare-repeat','stop-repeat','teach-start','teach-stop','teach-save','gripper-calibrate','check-frames'])
    p.add_argument('torque_state',nargs='?',choices=['on','off'])
    p.add_argument('--arm',choices=['left','right','both'])
    p.add_argument('--name',help='Unique measured pose name for teach-save')
    p.add_argument('--auto-reset-errors',action=argparse.BooleanOptionalAction,default=True,
        help='Start/restart: reset through existing procedure only after actual torque OFF is confirmed (default: enabled)')
    p.add_argument('--headless',action='store_true',help='Compatibility flag. Start and restart run without RViz. Use the rviz action to open it.')
    p.add_argument('--restore-owner-pid', type=int, help='Start the missing owner of this reviewed planning session')
    a=p.parse_args()
    if a.restore_owner_pid is not None and a.action!='start':p.error('--restore-owner-pid requires start')
    if a.headless and a.action not in ('start','restart'):p.error('--headless is only for start/restart')
    if a.action=='torque' and (not a.torque_state or not a.arm):p.error('torque requires on/off and --arm')
    if a.action=='reset-errors' and not a.arm:p.error('reset-errors requires --arm')
    if a.action!='torque' and a.torque_state:p.error('on/off is only for torque')
    if a.action.startswith('teach-') and not a.arm:p.error('teaching requires --arm')
    if a.action=='teach-save' and not a.name:p.error('teach-save requires --name')
    if a.action!='teach-save' and a.name:p.error('--name is only for teach-save')
    if a.action not in ('torque','reset-errors','teach-start','teach-stop','teach-save') and a.arm:p.error('--arm is only for torque/reset-errors/teaching')
    # The provider uses status to establish exclusive cold startup.
    # Only log tailing is independent of the planning lifecycle.
    if a.action=='logs':
        return Manager().logs()
    if a.action=='rviz':
        m=Manager()
        m.explicit_viewer=True
        try:
            with lifecycle_lock():
                return m.rviz()
        except BlockingIOError:
            # Start may still be warming cameras. The viewer has its own
            # process lock and needs only the MoveIt parameters.
            wait_for(m.container_running,25)
            return m.show_viewer()
    with lifecycle_lock():
        m=Manager()
        # Both the launch file and the companion process can open RViz.
        # Explicit user requests go through the standalone rviz action.
        m.headless=a.action in ('start','restart')
        m.auto_reset_errors=a.auto_reset_errors
        if a.action=='restart':m.stop();m.start()
        elif a.action=='start':
            try:
                if a.restore_owner_pid is None:m.start()
                else:m.start(restore_pid=a.restore_owner_pid)
            except CanPrecheckFailed as exc:
                print('RS_CAN_PRECHECK_FAILED:', ' '.join(str(exc).splitlines()), file=sys.stderr)
                raise SystemExit(2) from None
            except FeedbackOnlyStart as exc:
                print('RS_FEEDBACK_ONLY:',json.dumps(dict(pid=exc.pid,message=str(exc))),file=sys.stderr)
                raise SystemExit(3) from None
        elif a.action.startswith('teach-'):m.teach(a.action,a.arm,a.name)
        elif a.action=='hold':m.service('hold')
        elif a.action=='resume':print(m.resume(), flush=True)
        elif a.action=='torque':m.torque(a.torque_state=='on',a.arm)
        elif a.action=='reset-errors':m.reset(a.arm)
        else:getattr(m,a.action.replace('-','_'))()

if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        raise SystemExit(f'rebot-planning: {exc}')
