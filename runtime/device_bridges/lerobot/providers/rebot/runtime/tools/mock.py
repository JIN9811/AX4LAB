"""One-command mock launch; only the display GPU may be exposed, never robot devices."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
IMAGE='ax4lab-manipulation:jazzy'
NAME='rebot-vr-mock'
LABEL='local.rebot-vr-mock'


def run(*args):
    return subprocess.run(args,cwd=ROOT,check=True)


def owned_container():
    p=subprocess.run(['docker','inspect',NAME],capture_output=True,text=True)
    if p.returncode:
        return None
    c=json.loads(p.stdout)[0]
    if c['Config'].get('Labels',{}).get(LABEL)!=str(ROOT):
        raise SystemExit(f'{NAME} belongs to another workspace; not modifying it.')
    return c


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['build','start','check','stop','logs'])
    parser.add_argument('--rviz',action='store_true',help='Show RViz on the local X11 display')
    parser.add_argument('--software-rendering',action='store_true',
                        help='Use CPU rendering instead of the NVIDIA GPU for RViz')
    parser.add_argument('--web-cert',type=Path,help='Trusted HTTPS certificate for Quest access')
    parser.add_argument('--web-key',type=Path,help='HTTPS private key (read-only mount)')
    parser.add_argument('--web-port',type=int,default=8765)
    args=parser.parse_args()
    a=args.action
    if a=='build':
        if not (ROOT/'src/rebot_vr_mock/vendor/RS').exists():
            run(sys.executable,str(ROOT/'tools/fetch_model.py'))
        run('docker','build','-t',IMAGE,'.')
        return
    container=owned_container()
    if a=='start':
        if container and container['State']['Running']:
            print('Mock environment already running. Use check or logs.'); return
        if container:
            run('docker','rm',NAME)
        if not (ROOT/'src/rebot_vr_mock/vendor/RS').exists():
            raise SystemExit('Run tools/mock.py build first.')
        extra=[]
        launch_args=[]
        if args.rviz:
            auth=Path(os.environ.get('XAUTHORITY','/nonexistent'))
            if not os.environ.get('DISPLAY') or not auth.is_file():
                raise SystemExit('RViz needs DISPLAY and an existing XAUTHORITY file.')
            extra += ['-e','DISPLAY','-e','XAUTHORITY=/tmp/rebot.xauth',
                      '-v','/tmp/.X11-unix:/tmp/.X11-unix:ro','-v',f'{auth.resolve()}:/tmp/rebot.xauth:ro']
            if args.software_rendering:
                extra += ['-e','LIBGL_ALWAYS_SOFTWARE=1']
            else:
                extra += ['--gpus','all','-e','NVIDIA_DRIVER_CAPABILITIES=graphics,display,utility']
            launch_args += ['rviz:=true']
        if args.web_cert or args.web_key:
            if not args.web_cert or not args.web_key or not args.web_cert.is_file() or not args.web_key.is_file():
                raise SystemExit('Provide both existing --web-cert and --web-key files.')
            if not os.environ.get('REBOT_VR_TOKEN'):
                raise SystemExit('Set REBOT_VR_TOKEN before enabling the WebXR endpoint.')
            extra += ['-e','REBOT_VR_TOKEN','-p',f'{args.web_port}:8765',
                      '-v',f'{args.web_cert.resolve()}:/tmp/rebot.crt:ro',
                      '-v',f'{args.web_key.resolve()}:/tmp/rebot.key:ro']
            launch_args += ['web:=true']
        run('docker','run','-d','--init','--name',NAME,'--label',f'{LABEL}={ROOT}',
            '--user',f'{os.getuid()}:{os.getgid()}','--cap-drop=ALL','--security-opt=no-new-privileges',
            '-e','HOME=/tmp/rebot-home','-e','ROS_DOMAIN_ID=73',
            '-e','ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST',
            '-v',f'{ROOT}:/workspace',*extra,IMAGE,'bash','-c',
            'source /opt/ros/jazzy/setup.bash && colcon build --symlink-install && '
            'source install/setup.bash && exec ros2 launch rebot_vr_mock mock.launch.py '+ ' '.join(launch_args))
        print('Mock graph starting; no CAN or USB devices mapped.')
    elif not container:
        raise SystemExit('No mock container. Run start first.')
    elif a=='stop':
        run('docker','stop',NAME)
    elif a=='logs':
        run('docker','logs','--tail','70',NAME)
    else:
        run('docker','exec',NAME,'bash','-c',
            'source /workspace/install/setup.bash && python3 -m pytest -q && python3 tools/check_table_scene.py && python3 tools/check_home.py')


if __name__=='__main__':
    main()
