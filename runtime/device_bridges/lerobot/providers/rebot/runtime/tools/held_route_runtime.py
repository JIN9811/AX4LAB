"""Lifecycle of an isolated, execution-disabled MoveIt snapshot planner."""
import fcntl,json,os,subprocess,time,uuid
from pathlib import Path


def run_planner(root,folder,face,cancelled=lambda:False,tools_root=None,package_root=None,progress=lambda:None):
    root=Path(root).resolve();folder=Path(folder).resolve();folder.mkdir(parents=True,exist_ok=True)
    lockfile=root/'.runtime/held-route.lock';lockfile.parent.mkdir(parents=True,exist_ok=True)
    lock=lockfile.open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    name='rebot-held-plan-'+uuid.uuid4().hex[:10]
    command='source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; export PYTHONPATH=/workspace/tools:/workspace/src/rebot_vr_mock:$PYTHONPATH; exec "$@"'
    # Client and MoveIt server both run inside this job's container. A domain
    # number alone does not isolate it from an existing domain-177 preview.
    # Retain exited containers until diagnostics have been copied below.
    args=['docker','run','-d','--name',name,'--label','rebot.held.planner=1','--network','none','--user',f'{os.getuid()}:{os.getgid()}']
    for value in ['HOME=/tmp','ROS_DOMAIN_ID=177','ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST','OPENBLAS_NUM_THREADS=1','OMP_NUM_THREADS=1']:
        args+=['-e',value]
    args+=['-v',str(root)+':/workspace:ro','-v',str(folder)+':/results']
    if tools_root:args+=['-v',str(Path(tools_root).resolve())+':/workspace/tools:ro']
    if package_root:args+=['-v',str(Path(package_root).resolve())+':/workspace/src/rebot_vr_mock/rebot_vr_mock:ro']
    args+=['ax4lab-manipulation:jazzy','bash','-c',command,'bash','ros2','launch','/workspace/tools/held_route.launch.py']
    process=None
    try:
        subprocess.run(args,check=True,stdout=subprocess.DEVNULL)
        with (folder/'planner.log').open('w') as log:
            process=subprocess.Popen(['docker','exec',name,'bash','-c',command,'bash','python3','/workspace/tools/held_route_plan.py','--seed','/results/seed.json','--output','/results','--face',str(face)],stdout=log,stderr=subprocess.STDOUT)
            while process.poll() is None:
                if cancelled():raise RuntimeError('Complete route planning canceled; no motion')
                progress();time.sleep(.1)
        if process.returncode:raise RuntimeError('Complete route planning failed; see '+str(folder/'planner.log'))
        return json.loads((folder/('summary.json' if face=='all' else f'face-{face}.json')).read_text())
    finally:
        try:
            with (folder/'moveit.log').open('w') as log:
                subprocess.run(['docker','logs',name],stdout=log,stderr=subprocess.STDOUT,timeout=5)
        except (OSError,subprocess.SubprocessError):pass  # Diagnostics must not prevent cleanup.
        subprocess.run(['docker','stop','-t','3',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if process is not None and process.poll() is None:process.wait(timeout=5)
        subprocess.run(['docker','rm',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        lock.close()
