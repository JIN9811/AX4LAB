"""Check the real WebSocket→ROS boundary (no headset required)."""
import asyncio
import os
import signal
import sys
import subprocess
from pathlib import Path
import json
import time
import threading
import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from std_msgs.msg import String
import websockets
from rebot_vr_mock.xr_input import FrameDecoder
from rebot_vr_mock.xr_input import initialize_mock_session


async def check(received):
    async with websockets.connect('ws://127.0.0.1:8876') as ws:
        await ws.send(json.dumps({'type':'auth','token':'wrong'}))
        reply = json.loads(await ws.recv())
        assert reply['ok'] is False
    async with websockets.connect('ws://127.0.0.1:8876') as ws:
        await initialize_mock_session(ws, 'mock-test-token')
        await ws.send(json.dumps({'type':'status'}))
        status_reply = json.loads(await ws.recv())
        assert status_reply['status']['mode'] == 'HOLD'
        await ws.send(json.dumps({'type':'ping','client_time':time.time()}))
        assert json.loads(await ws.recv())['type']=='pong'
        packet = dict(side='left',seq=int(time.time()*1000),timestamp=time.time(),tracking_valid=True,
                      grip=False,trigger=0.5,frame='robot',position=[0,0,0],quaternion=[0,0,0,1])
        await ws.send(json.dumps({'type':'input','packet':packet}))
        end = time.monotonic()+2
        while not received and time.monotonic()<end:
            await asyncio.sleep(0.02)
        assert received and received[-1]['seq']==packet['seq'], received
        count = len(received)
        await ws.send(json.dumps({'type':'input','packet':packet | {'trigger':5}}))
        assert not json.loads(await ws.recv())['ok']
        await asyncio.sleep(0.1)
        assert len(received)==count
        # Exercise the actual XRoboToolkit wire decoder through WebSocket -> ROS.
        stamp = time.time() + 3600  # Deliberately unsynchronized Quest clock.
        hand = dict(pose='0.1,0.2,-0.3,0,0,0,1', grip=0.0, trigger=0.25,
                    primaryButton=False, secondaryButton=False)
        wire = json.dumps({'value': json.dumps(dict(timeStampNs=int(stamp*1e9),
            Input=1, appState={'focus': True}, Controller={'left': hand, 'right': hand}))})
        host_wall, host_mono = time.time(), time.monotonic()
        messages = FrameDecoder().feed('synthetic-quest-fixture', wire, host_wall,
                                       now_mono=host_mono, receipt_mono=host_mono-0.02)
        sequences = {m['packet']['seq'] for m in messages}
        for message in messages:
            await ws.send(json.dumps(message))
        end = time.monotonic()+2
        while not sequences.issubset({p['seq'] for p in received}) and time.monotonic()<end:
            await asyncio.sleep(0.02)
        actual = [p for p in received if p['seq'] in sequences]
        assert {p['side'] for p in actual} == {'left', 'right'}, actual
        assert all(p['tracking_valid'] and not p['grip'] for p in actual)
        assert all(abs(p['timestamp']-(host_wall-0.02))<1e-6 for p in actual)
        assert all(p['source_timestamp_ns']==int(stamp*1e9) for p in actual)
    Path('evidence/websocket.json').write_text(json.dumps(dict(authentication=True,clock_exchange=True,ros_delivery=True,malformed_rejection=True),indent=2))
    print('WebSocket auth, clock exchange, real ROS delivery and malformed rejection: PASS')
    print('Synthetic XRoboToolkit two-hand frame -> decoder -> WebSocket -> ROS, host receipt time + source metadata preserved despite clock offset: PASS')


if __name__=='__main__':
    rclpy.init()
    node = Node('websocket_acceptance')
    received = []
    node.create_subscription(String,'/vr/input',lambda m:received.append(json.loads(m.data)),10)
    def spin():
        try:
            rclpy.spin(node)
        except ExternalShutdownException:
            pass
    thread = threading.Thread(target=spin,daemon=True)
    thread.start()
    process=subprocess.Popen([sys.executable,'-c','from rebot_vr_mock.web_bridge import main; main()','--port','8876'],
        env=os.environ | {'REBOT_VR_TOKEN':'mock-test-token'},stdout=subprocess.DEVNULL,start_new_session=True)
    try:
        time.sleep(2)
        asyncio.run(check(received))
    finally:
        os.killpg(process.pid,signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL)
            process.wait()
        rclpy.shutdown()
        thread.join(timeout=2)
        node.destroy_node()
