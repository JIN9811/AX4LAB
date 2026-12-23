"""Optional, host-side CUDA worker owned by one planning session."""
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
import subprocess
import time


class ResidentCuRobo:
    def __init__(self, root):
        self.root = root
        self.process = self.folder = None
        self.retry_after = 0.
        self.reason = 'unloaded'

    def status(self):
        process, folder = self.process, self.folder
        if process is None or folder is None:
            return dict(state=self.reason)
        if process.poll() is not None:
            return dict(state='unavailable', exit_code=process.returncode)
        try:
            return json.loads((folder / 'gpu.json').read_text())
        except (OSError, ValueError):
            return dict(state='loading')

    def start(self, folder, log):
        # Called under the owning PickPlannerWorker lock. A missing GPU or an
        # incompatible environment must never prevent native planning.
        if self.process is not None and self.process.poll() is None:
            return
        if time.monotonic() < self.retry_after:
            return
        interpreter = os.environ.get('REBOT_CUROBO_PYTHON', str(_rebot_paths.curobo_python))
        if not interpreter or not os.access(interpreter, os.X_OK) or not Path(interpreter).is_file():
            self.reason = 'disabled' if not interpreter else 'not_installed'
            return
        self.retry_after = time.monotonic() + 60.
        self.folder = folder
        self.process = None
        try:
            for name in ('gpu.json', 'gpu.sock'):
                (folder / name).unlink(missing_ok=True)
            env = os.environ.copy()
            for key in ('PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV'):
                env.pop(key, None)
            cuda = env.get('REBOT_CUDA_HOME', '/usr/local/cuda')
            env.update(CUDA_HOME=cuda, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='2',
                       MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1',
                       PATH=cuda + '/bin:' + env.get('PATH', ''),
                       LD_LIBRARY_PATH=os.pathsep.join(filter(None, [cuda + '/lib64', env.get('LD_LIBRARY_PATH')])))
            with log.open('ab') as output:
                self.process = subprocess.Popen(
                    [interpreter, '-u', str(self.root / 'tools/curobo_worker.py'), str(folder), str(os.getpid())],
                    env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        except (OSError, ValueError):
            self.reason = 'unavailable'

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=1.)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2.)
        self.process = self.folder = None
        self.reason = 'unloaded'
        self.retry_after = 0.
