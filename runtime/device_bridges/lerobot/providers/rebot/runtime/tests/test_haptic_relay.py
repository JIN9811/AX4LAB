"""Isolated ROS -> authenticated WebSocket -> SDK worker; no hardware or Quest."""
import asyncio
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import pytest
pytest.importorskip('rclpy')
import rclpy
from std_msgs.msg import String
import websockets
from rebot_vr_mock.gripper_haptics import HapticSender


def test_ros_contact_reaches_sdk_only_after_subscription():
    root=Path(__file__).parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=dict(os.environ,REBOT_VR_TOKEN='test-only',
             PYTHONPATH=str(root/'src/rebot_vr_mock')+os.pathsep+os.environ.get('PYTHONPATH',''))
    script=('from rebot_vr_mock import web_bridge as w; '
            f'w.get_package_share_directory=lambda _: {str(root/"src/rebot_vr_mock")!r}; w.main()')
    process=subprocess.Popen([sys.executable,'-c',script,'--host','127.0.0.1','--port',str(port)],env=env,
                             stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    rclpy.init();node=rclpy.create_node('haptic_relay_test')
    pub=node.create_publisher(String,'/hardware/gripper_contact',1)
    calls=[];done=threading.Event()
    def send(device,payload):
        calls.append((device,json.loads(payload)));done.set();return 0
    sender=HapticSender(send,lambda:'quest-test',{'left':'left','right':'right'})
    async def check():
        deadline=time.monotonic()+5
        while True:
            try:ws=await websockets.connect(f'ws://127.0.0.1:{port}');break
            except OSError:
                if time.monotonic()>deadline:raise
                await asyncio.sleep(.05)
        try:
            await ws.send(json.dumps({'type':'auth','token':'test-only'}))
            assert json.loads(await ws.recv())['ok']
            while pub.get_subscription_count()==0:
                assert time.monotonic()<deadline
                await asyncio.sleep(.05)
            pub.publish(String(data=json.dumps(dict(type='gripper_contact',side='left',stamp=time.monotonic()))))
            with pytest.raises(asyncio.TimeoutError):await asyncio.wait_for(ws.recv(),.1)
            await ws.send(json.dumps(dict(type='haptics',enabled=True)))
            assert json.loads(await ws.recv())['type']=='haptics'
            pub.publish(String(data=json.dumps(dict(type='gripper_contact',side='right',stamp=time.monotonic()))))
            sender.submit(json.loads(await asyncio.wait_for(ws.recv(),1)))
            for _ in range(50):
                if done.is_set():break
                await asyncio.sleep(.01)
            assert done.is_set()
            assert json.loads(calls[0][1]['value'])['hand']=='right'
        finally:await ws.close()
    try:asyncio.run(check())
    finally:
        sender.close();node.destroy_node();rclpy.shutdown()
        process.send_signal(signal.SIGINT)
        try:process.communicate(timeout=3)
        except subprocess.TimeoutExpired:process.kill();process.communicate()
