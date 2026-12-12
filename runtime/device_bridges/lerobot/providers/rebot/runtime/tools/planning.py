#!/usr/bin/env python3
"""Manage this workstation's physical MoveIt session, preserving motor HOLD on stop."""
import argparse
from contextlib import contextmanager
import fcntl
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
        '--preserve-planning-support','--gravity-compensation',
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


class Manager:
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

    def start_owner(self):
        # The hardware owner itself acquires the exclusive CAN lock.
        started=time.time()
        command = ros_command(owner_command(startup_reset=self.auto_reset_errors))
        if self.separate_owner_scope:
            # Stopping the RViz rearm service must never stop the CAN owner.
            command = ['systemd-run', '--user', '--scope', '--quiet', '--collect',
                       '--description=Rebot planning motor owner', *command]
        with LOG.open('a') as out:
            child=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
        def ready():
            if child.poll() is not None:raise RuntimeError('Motor owner exited; see '+str(LOG))
            s=self.state()
            if s.get('timestamp',0)>started:
                self.check_feedback_errors(s)
            return s if s.get('timestamp',0)>started and time.time()-s.get('timestamp',0)<.7 and set(s.get('raw',{}))=={'left','right'} else False
        s=wait_for(ready,20)
        if s.get('startup_reset_result'):print(s['startup_reset_result'],flush=True)
        if s.get('fault'):raise RuntimeError('Existing motor fault retained: '+s['fault'])

    @staticmethod
    def check_feedback_errors(state):
        if state.get('fault'):
            raise RuntimeError('Existing motor fault retained: '+state['fault'])
        errors=state.get('feedback_errors',{})
        if errors:
            raise RuntimeError('Motor feedback unavailable: '+
                               '; '.join(f'{side}: {message}' for side,message in errors.items())+
                               '. Resolve feedback, then retry start; the existing owner is retained.')

    def prepare_snapshot(self):
        s=self.state(True)
        saved_path=RUNTIME/'motor-hold-targets.json'
        saved=json.loads(saved_path.read_text()) if saved_path.exists() else {}
        arms=saved.get('arms',{})
        # Only used to seed the planning model. Motor enable independently checks
        # fresh running modes and refuses missing support for already-running motors.
        snapshot={side:arms.get(side,dict(arm=dict(target=s['raw'][side][:6]))) for side in ('left','right')}
        (ROOT/'.runtime/planning/recovery-hold.json').write_text(json.dumps(dict(arms=snapshot,timestamp=time.time()),indent=2))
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
                return json.loads(run(['docker', 'exec', NAME, 'bash', '-c', script]))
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
            state = self.state(True)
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

    def start(self):
        self.lifecycle_status('starting',error='')
        try:self._start()
        except Exception as exc:
            self.lifecycle_status('startup_failed',error=str(exc));raise
        self.lifecycle_status('ready',error='')

    def _start(self):
        owners=self.owners()
        if owners:
            if len(owners)==1 and self.container_running():
                s=self.state(True)
                if s.get('fault'):
                    if not self.auto_reset_errors:raise RuntimeError(s['fault'])
                    # Existing service reads fresh run modes for all 14 motors.
                    # Never infer OFF from saved flags or send an automatic disable.
                    try:self.service('reset-errors')
                    except RuntimeError as exc:
                        raise RuntimeError('Automatic reset refused; no torque OFF sent: '+str(exc)) from exc
                    s=wait_for(lambda:(state if not state.get('fault') else False)
                               if (state:=self.state(True)) else False,3)
                if not s.get('enabled') or s.get('released_sides'):
                    # Reset keeps the owner alive but removes its HOLD targets.
                    # Follow the normal enable path before asking for a target.
                    self.service('ready')
                    self.service('torque-on')
                    wait_for(lambda:self.state(True).get('gravity_ready'),15)
                    self.rearm()
                else:
                    self.service('ready')
                    if s.get('hold_requested') or not self.model_status()['valid']:self.rearm()
                self.rviz()
                self.reconnect_tracking()
                self.wait_auxiliary()
                print('Planning ready; existing session and search/place window reused. No trajectory executed.');return
            if len(owners)!=1:
                raise RuntimeError('Multiple planning motor owners; refusing ambiguous startup')
            s=self.state(True)
            self.check_feedback_errors(s)
            if (s.get('pid')!=owners[0] or set(s.get('raw',{}))!={'left','right'}
                    or any(s.get('tracking',{}).values()) or s.get('recovery',{}).get('busy')):
                raise RuntimeError('Existing motor owner is not ready/idle; no second owner started')
            print('Resuming startup with the existing motor owner.',flush=True)
        else:
            if self.container_running():raise RuntimeError('Planning container already running without owner; run stop first')
            self.start_owner()
        self.prepare_snapshot()
        print(run(['docker','start',NAME]),flush=True)
        self.service('ready')
        self.service('torque-on')
        wait_for(lambda:self.state(True).get('gravity_ready'),15)
        self.rearm()
        self.rviz()
        self.reconnect_tracking()
        self.wait_auxiliary()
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
        print(json.dumps(dict(container_running=self.container_running(),motor_pids=self.owners(),
            status_age_s=round(time.time()-s['timestamp'],3) if s else None,
            lifecycle=__import__('planning_services').read_state(ROOT),
            **{k:s.get(k) for k in ('enabled','hold_requested','fault','feedback_errors','gripper_coordinates','gravity_ready','tracking','side_errors','teaching','teaching_rearm')}),indent=2))

    def logs(self):
        print(run(['docker','logs','--tail','30',NAME]))
        if LOG.exists():print('\n'.join(LOG.read_text(errors='replace').splitlines()[-25:]))
        if self.container_running():
            print(run(['docker','exec',NAME,'bash','-c','test ! -f /tmp/planning-execution.log || tail -25 /tmp/planning-execution.log']))

    def torque(self,on,arm):
        if self.owners():
            self.service('torque-on' if on else 'torque-off',arm)
            if on:
                if not self.container_running():raise RuntimeError('Planning container absent; motors remain HOLD')
                s=self.state(True)
                if s.get('released_sides') or set(s.get('support_torque',{}))!={'left','right'}:
                    print('Selected arm enabled in HOLD; full planning resumes after both arms are enabled.')
                else:self.rearm()
        elif on:raise RuntimeError('Run rebot-planning start first to restore MIT HOLD')
        else:self.one_shot('torque-off',arm)

    def one_shot(self,command,arm):
        args=owner_command()+['--command',command,'--arm',arm]
        print(run(ros_command(args)),flush=True)

    def reset(self,arm):
        if self.owners():self.service('reset-errors',arm)
        else:self.one_shot('reset-errors',arm)

    def rviz(self):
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
        print(run([sys.executable,script,'rviz'],timeout=65),flush=True)


def main():
    if sys.argv[1:2] == ['check-frames']:
        from check_workcell_frames import main as check_frames
        raise SystemExit(check_frames(sys.argv[2:]))
    if len(sys.argv)>1 and sys.argv[1]=='gripper-calibrate':
        from gripper_calibrate import main as calibrate
        return calibrate(sys.argv[2:])
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['start','stop','restart','status','logs','hold','resume','torque','reset-errors','rviz','prepare-repeat','stop-repeat','teach-start','teach-stop','teach-save','gripper-calibrate','check-frames'])
    p.add_argument('torque_state',nargs='?',choices=['on','off'])
    p.add_argument('--arm',choices=['left','right','both'])
    p.add_argument('--name',help='Unique measured pose name for teach-save')
    p.add_argument('--auto-reset-errors',action=argparse.BooleanOptionalAction,default=True,
        help='Start/restart: reset through existing procedure only after actual torque OFF is confirmed (default: enabled)')
    a=p.parse_args()
    if a.action=='torque' and (not a.torque_state or not a.arm):p.error('torque requires on/off and --arm')
    if a.action=='reset-errors' and not a.arm:p.error('reset-errors requires --arm')
    if a.action!='torque' and a.torque_state:p.error('on/off is only for torque')
    if a.action.startswith('teach-') and not a.arm:p.error('teaching requires --arm')
    if a.action=='teach-save' and not a.name:p.error('teach-save requires --name')
    if a.action!='teach-save' and a.name:p.error('--name is only for teach-save')
    if a.action not in ('torque','reset-errors','teach-start','teach-stop','teach-save') and a.arm:p.error('--arm is only for torque/reset-errors/teaching')
    with lifecycle_lock():
        m=Manager()
        m.auto_reset_errors=a.auto_reset_errors
        if a.action=='restart':m.stop();m.start()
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
