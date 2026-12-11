"""The existing native pick planner, launched inside the isolated ROS75 worker."""
import os
import subprocess
import time
from tempfile import TemporaryDirectory
from pick_planner_worker import PickPlannerWorker


class Planner(PickPlannerWorker):
    def _start(self,canceled):
        if os.environ.get('ROS_DOMAIN_ID')!='75':raise RuntimeError('Isolated planner only')
        if self._process is not None and self._process.poll() is None:return
        self._stop()
        if self.closing.is_set() or canceled():raise InterruptedError('Planner canceled')
        self._folder=TemporaryDirectory(prefix='planner-',dir='/sim/search')
        from pathlib import Path
        params=Path(self._folder.name)/'params.yaml'
        subprocess.run(['python3','/workspace/console/runtime/planning_parameters.py',
                        '--node-name','graspnet_pick_planner','--output',str(params)],check=True,
                       stdout=subprocess.DEVNULL,timeout=30)
        with self.log.open('ab') as log:
            self._process=subprocess.Popen(['/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/graspnet_pick_plan',
                '--worker','--ros-args','--params-file',str(params)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,bufsize=0)
        reply=self._read_reply(time.monotonic()+55,canceled)
        if reply.get('ok') is not True:raise RuntimeError(str(reply))

    def _stop(self):
        process,self._process=self._process,None;self._buffer=b''
        if process is not None:
            process.stdin.close()
            try:process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:process.kill();process.wait()
            process.stdout.close()
        if self._folder is not None:self._folder.cleanup();self._folder=None
