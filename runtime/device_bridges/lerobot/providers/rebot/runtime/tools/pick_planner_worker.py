"""Resident native MoveIt planner for private grasp-search snapshots."""
import json
import os
from pathlib import Path
import select
import subprocess
from tempfile import TemporaryDirectory
import threading
import time

from curobo_resident import ResidentCuRobo
from feedback_cpus import cpu_partition


ROOT = Path(__file__).resolve().parents[1]
CONTAINER = "rebot-task-console"


def planner_cpu_list(cpu_root=Path('/sys/devices/system/cpu')):
    """Leave one fast core per large CPU cluster free of planner bursts."""
    planner, _ = cpu_partition(cpu_root)
    return ','.join(map(str, sorted(planner)))

REPLY = b"REBOT_PICK_PLAN "
STAGE = b"REBOT_PICK_STAGE "
START = """
source /opt/ros/jazzy/setup.bash
source /workspace/install/setup.bash
source /opt/rebot-bt/install/setup.bash
printf '%s\n' "$$" > "$1/worker.pid"
printf '%s\n' 'REBOT_PICK_STAGE parameters'
python3 /workspace/console/runtime/planning_parameters.py --node-name graspnet_pick_planner \
  --output "$1/params.yaml" >&2
printf '%s\n' 'REBOT_PICK_STAGE native_load'
export REBOT_CUROBO_DIR="$1"
planner=/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/graspnet_pick_plan
# Local builds can update the private pick worker without replacing the
# running task console or changing any other MoveIt process.
overlay=/workspace/.runtime/mtc-acceleration
if [ -x "$overlay/graspnet_pick_plan" ] && (cd /workspace && sha256sum --quiet -c "$overlay/source.sha256" >/dev/null 2>&1); then
  export AMENT_PREFIX_PATH="$overlay/rebot_pinocchio_kinematics:$AMENT_PREFIX_PATH"
  export LD_LIBRARY_PATH="$overlay/rebot_pinocchio_kinematics/lib:$LD_LIBRARY_PATH"
  planner="$overlay/graspnet_pick_plan"
elif [ -f "$overlay/contacts.sha256" ] && (cd /workspace && sha256sum --quiet -c "$overlay/contacts.sha256" >/dev/null 2>&1); then
  # The shared contact worker pool is an independent MoveIt plugin. A
  # console rebuild need not invalidate a matching plugin or load an old planner.
  export AMENT_PREFIX_PATH="$overlay/rebot_pinocchio_kinematics:$AMENT_PREFIX_PATH"
  export LD_LIBRARY_PATH="$overlay/rebot_pinocchio_kinematics/lib:$LD_LIBRARY_PATH"
fi
if [ -n "$REBOT_PLANNER_CPUS" ] && command -v taskset >/dev/null; then
  taskset -pc "$REBOT_PLANNER_CPUS" "$$" >&2 || echo 'Using container CPU set' >&2
fi
# The parallel MoveIt lanes share the host's memory with camera and GPU
# processes. Bound glibc's per-thread arenas without limiting the lanes.
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-4}"
exec "$planner" \
  --worker --ros-args --params-file "$1/params.yaml"
"""
STOP = """
import os, pathlib, signal, sys, time
folder=pathlib.Path(sys.argv[1])
deadline=time.monotonic()+2
while len(sys.argv)<3 and not (folder/'worker.pid').is_file() and time.monotonic()<deadline:
 time.sleep(.05)
try: pid=int(sys.argv[2] if len(sys.argv)>2 else (folder/'worker.pid').read_text())
except (OSError,ValueError) as exc: raise SystemExit('Native owner identity unavailable: '+str(exc))
def identity():
 try:
  proc=pathlib.Path('/proc')/str(pid)
  fields=(proc/'stat').read_text().rsplit(') ',1)[1].split()
  args=(proc/'cmdline').read_bytes().decode().split('\\0')
  if fields[0] in ('Z','X'): return None
  if str(folder) not in args and str(folder/'params.yaml') not in args: return None
  return fields[19]
 except (OSError,ValueError,IndexError,UnicodeError): return None
owned=identity()
if owned is None: raise SystemExit(0)
for sig in (signal.SIGTERM,signal.SIGKILL):
 if identity()!=owned: raise SystemExit(0)
 try: os.kill(pid,sig)
 except ProcessLookupError: raise SystemExit(0)
 deadline=time.monotonic()+2
 while time.monotonic()<deadline:
  if identity()!=owned: raise SystemExit(0)
  time.sleep(.05)
raise SystemExit('Owned native planner still running after bounded stop')
"""


def stop_native_owner(folder, pid=None):
    """Confirm termination of only the native process with this unique token."""
    error = ''
    args = [str(folder), *([str(pid)] if pid is not None else [])]
    try:
        result = subprocess.run(
            ['docker','exec',CONTAINER,'python3','-c',STOP,*args],
            timeout=7,capture_output=True,text=True)
        if result.returncode == 0:
            return
        error = result.stderr.strip() or result.stdout.strip() or f'exit {result.returncode}'
    except (OSError, subprocess.TimeoutExpired) as exc:
        error = str(exc)
    try:
        state = subprocess.run(['docker','inspect','--format','{{.State.Running}}',CONTAINER],
                               timeout=2,capture_output=True,text=True)
        if state.returncode == 0 and state.stdout.strip() == 'false':
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise RuntimeError('Native planner stop unconfirmed: '+error)


class PickPlannerWorker:
    def __init__(self, log):
        self.log = log
        self._gpu = ResidentCuRobo(ROOT)
        self.compact_cartesian = False
        self.candidate_queue = self.paired_return = self.connected_return = self._proposals = self.connected_route = self.plan_after_rank = self.platen_sweeps = False
        self._ompl_mode = 'lazy' if os.environ.get('REBOT_OMPL_MODE') == 'lazy' else 'resident'
        self.lock = threading.Lock()
        self.closing = threading.Event()
        self._process = self._folder = None
        self._buffer = b""
        self._status_lock = threading.Lock()
        self._status = dict(state="unloaded", ready=False, candidate_workers=0, stage=None, attempt=0,
                            startup_s=None, preload_s=None, check_s=None, stages_s={}, error="", reload_reason="",
                            telemetry_error="")
        self._startup_started = self._stage_started = None

    def status(self):
        # The heartbeat must not wait on a long startup or an active plan.
        with self._status_lock:
            value = dict(self._status, stages_s=dict(self._status['stages_s']))
        process = self._process
        if value['ready'] and (process is None or process.poll() is not None):
            value.update(state="failed", ready=False, error="Native pick planner exited; readiness must be restored")
        value['curobo'] = self._gpu.status()
        value['ompl_mode'] = self._ompl_mode
        value['candidate_queue'] = self.candidate_queue
        value['paired_return'] = self.paired_return
        value['connected_return'] = self.connected_return
        value['connected_route'] = self.connected_route
        value['compact_cartesian'] = self.compact_cartesian
        return value

    def _record_status(self):
        # Diagnostics cannot change worker readiness or interrupt its cleanup.
        try:
            with self.log.open("a") as log:
                log.write("REBOT_PICK_PRELOAD " + json.dumps(dict(timestamp=time.time(), **self.status())) + "\n")
        except Exception as exc:
            with self._status_lock:
                self._status['telemetry_error'] = str(exc)

    def _startup_stage(self, stage):
        now = time.monotonic()
        with self._status_lock:
            if self._startup_started is None:
                return
            previous = self._status['stage']
            if previous:
                self._status['stages_s'][previous] = now - self._stage_started
            self._status['stage'] = stage
            self._stage_started = now
        self._record_status()

    def _finish_startup(self, error=""):
        now = time.monotonic()
        with self._status_lock:
            if self._startup_started is None:
                return
            stage = self._status['stage']
            self._status['stages_s'][stage] = now - self._stage_started
            self._status.update(state="failed" if error else "loaded", ready=False,
                                stage=stage if error else None, error=error,
                                startup_s=now-self._startup_started)
            self._startup_started = self._stage_started = None
        self._record_status()

    def _read_reply(self, deadline, canceled):
        output = self._process.stdout
        while not (self.closing.is_set() or canceled()):
            while b"\n" in self._buffer:
                line, self._buffer = self._buffer.split(b"\n", 1)
                if line.startswith(REPLY):
                    return json.loads(line[len(REPLY):])
                if line.startswith(STAGE):
                    stage = line[len(STAGE):].decode()
                    if stage in ("parameters", "native_load"):
                        self._startup_stage(stage)
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("Native pick planner timed out")
            if select.select([output], [], [], .1)[0]:
                chunk = os.read(output.fileno(), 4096)
                if not chunk:
                    raise ConnectionError(f"Native pick planner exited. See {self.log}")
                self._buffer += chunk
                if len(self._buffer) > 1048576:
                    raise ValueError("Oversize native pick planner response")
        raise InterruptedError("Native pick planning canceled")

    def _start(self, canceled):
        if self._process is not None and self._process.poll() is None:
            return
        self._stop()
        if self.closing.is_set() or canceled():
            raise InterruptedError("Native pick planning canceled")
        with self._status_lock:
            self._startup_started = self._stage_started = time.monotonic()
            self._status.update(state="loading", ready=False, stage="launch_setup",
                                attempt=self._status['attempt']+1, startup_s=None, stages_s={}, error="")
        self._record_status()
        try:
            self._folder = TemporaryDirectory(prefix="graspnet-worker-", dir=ROOT / ".runtime/task-console")
            with self.log.open("ab") as log:
                self._process = subprocess.Popen(
                    ["docker", "exec", "-i", "-e", "RCUTILS_LOGGING_USE_STDOUT=0",
                     "-e", "REBOT_PLANNER_CPUS=" + planner_cpu_list(),
                     "-e", "REBOT_MTC_CANDIDATE_WORKERS=" + os.environ.get("REBOT_MTC_CANDIDATE_WORKERS", "3"),
                     "-e", "REBOT_OMPL_MODE=" + self._ompl_mode, CONTAINER, "bash", "-ec", START, "pick", self._mounted()],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, bufsize=0,
                )
            reply = self._read_reply(time.monotonic() + 55, canceled)
            if reply.get("ok") is not True:
                raise RuntimeError(str(reply.get("error", "Native pick planner could not start")))
            with self._status_lock:
                self._status['candidate_workers'] = reply.get('candidate_workers', 1)
            self._proposals = reply.get("curobo_proposals") is True
            self.compact_cartesian = reply.get("compact_cartesian") is True
            self.plan_after_rank = reply.get("plan_after_rank") is True
            self.candidate_queue = reply.get("candidate_queue") is True
            self.paired_return = reply.get("paired_return") is True
            self.connected_return = reply.get("connected_return") is True
            self.connected_route = reply.get("connected_route") is True
            self.platen_sweeps = reply.get("platen_sweeps") is True
            if self._proposals:
                self._gpu.start(Path(self._folder.name), self.log)
            self._finish_startup()
        except BaseException as exc:
            try:
                self._finish_startup(str(exc))
            finally:
                self._stop()
            raise

    def _mounted(self):
        return "/data/" + Path(self._folder.name).name

    def _stop(self):
        self.compact_cartesian = False
        with self._status_lock:
            self._status['candidate_workers'] = 0
        self.candidate_queue = self.paired_return = self.connected_return = self._proposals = self.connected_route = self.plan_after_rank = self.platen_sweeps = False
        self._gpu.close()
        process = self._process
        self._buffer = b""
        try:
            if process is not None:
                try:
                    process.stdin.close()
                except (OSError, ValueError):
                    pass
                try:
                    process.wait(timeout=.4)
                except subprocess.TimeoutExpired:
                    pass
            # A disconnected Docker client does not prove the native child
            # exited. Keep its unique folder until the container confirms it.
            if self._folder is not None and (
                    (Path(self._folder.name)/'worker.pid').is_file()
                    or (process is not None and process.poll() != 0)):
                self._stop_native()
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=2)
                process.stdout.close()
            if self._folder is not None:
                self._folder.cleanup()
                self._folder = None
            self._process = None
        except Exception as exc:
            with self._status_lock:
                self._status.update(state='failed',ready=False,error='Native planner cleanup failed: '+str(exc))
            raise

    def _stop_native(self):
        stop_native_owner(self._mounted())

    def warm(self, canceled=lambda: False):
        while True:
            if self.closing.is_set() or canceled():
                raise InterruptedError("Native pick planning canceled")
            if self.lock.acquire(timeout=.1):
                break
        started = time.monotonic()
        try:
            with self._status_lock:
                self._status.update(state="checking", ready=False, stage="configuration", error="",
                                    preload_s=None, check_s=0.)
            # The same native configuration check used by plan requests also
            # detects a live worker invalidated by move_group reconnection.
            self._request({"warm": True}, canceled, timeout=10)
            if self._proposals:
                self._gpu.start(Path(self._folder.name), self.log)
        except BaseException as exc:
            with self._status_lock:
                self._status.update(state="failed", ready=False, error=str(exc), preload_s=time.monotonic()-started)
            self._record_status()
            raise
        else:
            with self._status_lock:
                self._status.update(state="ready", ready=True, stage=None, error="", preload_s=time.monotonic()-started)
            self._record_status()
        finally:
            self.lock.release()

    def retry_gpu(self):
        if not self.lock.acquire(blocking=False):
            return
        try:
            if self._proposals and not self.closing.is_set() and self._folder is not None:
                self._gpu.start(Path(self._folder.name), self.log)
        finally:
            self.lock.release()

    def plan(self, directory, canceled):
        with self.lock:
            self._request({"directory": directory}, canceled)

    def cartesian(self, request, canceled):
        """Send the complete future state and receive the path without the echoed meshes."""
        from moveit_msgs.srv import GetCartesianPath
        from rclpy.serialization import deserialize_message, serialize_message
        with TemporaryDirectory(prefix="graspnet-mtc-", dir=ROOT / ".runtime/task-console") as name:
            folder = Path(name)
            (folder / "cartesian.cdr").write_bytes(serialize_message(request))
            with self.lock:
                self._request({"directory": "/data/" + folder.name, "compact_cartesian": True}, canceled)
            return deserialize_message((folder / "cartesian-result.cdr").read_bytes(), GetCartesianPath.Response)

    def scene(self, canceled=lambda: False, *, idle_only=False):
        from planning_scene_reader import SceneReader
        # A lost Python service reply may use the independent rclcpp reader.
        # Never queue this fallback behind motion planning or start a worker.
        if not self.lock.acquire(blocking=not idle_only):
            return None
        try:
            if idle_only and (self._process is None or self._process.poll() is not None or self.closing.is_set()):
                return None
            if not hasattr(self, '_scene_reader'):
                self._scene_reader = SceneReader()
            def request(folder, known):
                (folder/'snapshot-request.json').write_text(json.dumps(known))
                self._request({'directory':'/data/'+folder.name, 'scene_snapshot':True}, canceled)
            return self._scene_reader.read(ROOT/'.runtime/task-console', request)
        finally:
            self.lock.release()

    def _request(self, request, canceled, timeout=None):
        for _ in range(2):
            self._start(canceled)
            checking = request.get('warm') is True
            if checking:
                with self._status_lock:
                    self._status.update(state="checking", ready=False, stage="configuration")
            checked_at = time.monotonic()
            try:
                try:
                    if canceled() or self.closing.is_set():
                        raise InterruptedError("Native pick planning canceled")
                    self._process.stdin.write(json.dumps(request).encode() + b"\n")
                    reply = self._read_reply(None if timeout is None else time.monotonic()+timeout, canceled)
                finally:
                    if checking:
                        elapsed = time.monotonic()-checked_at
                        with self._status_lock:
                            self._status['check_s'] += elapsed
            except BaseException:
                self._stop()
                raise
            if reply.get("configuration_ready") is False:
                with self._status_lock:
                    self._status.update(state="failed", ready=False, stage="configuration",
                                        error=str(reply.get("error", "Active MoveIt configuration validation failed")))
                self._record_status()
            elif not checking and reply.get("configuration_ready") is True:
                with self._status_lock:
                    self._status.update(state="ready", ready=True, stage=None, error="")
            if reply.get("ok") is True:
                if not checking:
                    with self._status_lock:
                        self._status.update(state="ready", ready=True, stage=None, error="")
                return
            if not reply.get("reload"):
                raise RuntimeError(f'MTC planning failed: {reply.get("error", "unknown failure")}')
            with self._status_lock:
                self._status['reload_reason'] = str(reply.get('error', 'Active planning configuration changed'))
            self._stop()
        raise RuntimeError("MoveIt planning configuration changed again during reload")

    def close(self, timeout=2.):
        self.closing.set()
        if not self.lock.acquire(timeout=timeout):
            with self._status_lock:
                self._status.update(state='failed',ready=False,error='Native planner active operation did not stop')
            raise RuntimeError('Native planner active operation did not stop within shutdown deadline')
        try:
            self._stop()
            with self._status_lock:
                self._status.update(state="closed", ready=False, stage=None)
        finally:
            self.lock.release()
