"""Run with Isaac 6.2 python.sh. Only domain 75 is accepted."""
import argparse
import asyncio
import os
from pathlib import Path
import signal
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--headless',action='store_true')
parser.add_argument('--cameras',choices=['off','front','all'],default='front')
parser.add_argument('--specimen',action='store_true',help='Add a 25.6 mm dynamic test cube')
parser.add_argument('--printer-specimen',choices=['printer_left','printer_right'])
args=parser.parse_args()
if os.environ.get('ROS_DOMAIN_ID')!='75':raise SystemExit('Set ROS_DOMAIN_ID=75; physical domains are forbidden')
from isaacsim import SimulationApp
app=SimulationApp({'headless':args.headless,'width':1100,'height':750,'anti_aliasing':0,
                  'renderer':'RaytracedLighting'})
import omni.kit.app, omni.timeline
from scene_setup import prepare, STATE
from runtime import Runtime
manager=omni.kit.app.get_app().get_extension_manager()
for name in ('isaacsim.ros2.bridge','isaacsim.code_editor.python_server'):
    manager.set_extension_enabled_immediate(name,True)
runtime=None;cameras=None;stopping=False
def stop(*_):
    global stopping
    stopping=True
signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
async def initialize():
    snapshot,limits,home=await prepare()
    if args.printer_specimen:
        from printer_specimen import spawn
        spawn(args.printer_specimen)
    elif args.specimen:
        from scene_setup import add_specimen
        add_specimen((.05,-.1,.013))
    omni.timeline.get_timeline_interface().play()
    for _ in range(12):await omni.kit.app.get_app().next_update_async()
    return Runtime(snapshot,limits,home)
try:
    task=asyncio.ensure_future(initialize())
    while not task.done() and app.is_running() and not stopping:app.update()
    runtime=task.result()
    if not args.headless:
        from omni.kit.viewport.utility import get_active_viewport
        viewport=get_active_viewport()
        if viewport is not None:viewport.camera_path='/World/OverviewCamera'
    if args.cameras!='off':
        from cameras import Cameras
        cameras=Cameras(runtime,wrists=args.cameras=='all')
    print('AX4LAB_ISAAC_READY domain=75 backend=physx',flush=True)
    while app.is_running() and not stopping:app.update()
except Exception:
    import traceback
    traceback.print_exc()
    sys.stderr.flush()
    raise
finally:
    if cameras is not None:cameras.close()
    if runtime is not None:runtime.close()
    omni.timeline.get_timeline_interface().stop()
    app.close()
