"""Optional authenticated WebXR input for the mock graph only."""
import argparse
import asyncio
from http import HTTPStatus
import json
import os
import queue
import contextlib
from pathlib import Path
import secrets
import ssl
import sys
import threading
import time
import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from std_msgs.msg import String
from std_srvs.srv import Trigger
from ament_index_python.packages import get_package_share_directory
import websockets
from .mapping import parse_packet
from .gripper_haptics import fresh_event


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--cert')
    parser.add_argument('--key')
    args=parser.parse_args(rclpy.utilities.remove_ros_args(sys.argv)[1:])
    token=os.environ.get('REBOT_VR_TOKEN','')
    if not token:
        raise SystemExit('Set REBOT_VR_TOKEN; never put it in a URL.')
    if args.host not in ('127.0.0.1','localhost') and not (args.cert and args.key):
        raise SystemExit('A non-loopback listener requires TLS cert and key.')
    context=None
    if args.cert and args.key:
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.cert,args.key)
    rclpy.init()
    node=Node('webxr_mock_bridge')
    publisher=node.create_publisher(String,'/vr/input',10)
    status={'backend':None}
    def on_status(msg):
        status.clear(); status.update(json.loads(msg.data)); status['_received']=time.monotonic()
    node.create_subscription(String,'/vr/status',on_status,1)
    clients={mode:node.create_client(Trigger,'/vr/'+mode) for mode in ('arm','reset')}
    def spin():
        try:
            rclpy.spin(node)
        except ExternalShutdownException:
            pass
    thread=threading.Thread(target=spin,daemon=True)
    thread.start()
    html=(Path(get_package_share_directory('rebot_vr_mock'))/'web/index.html').read_bytes()
    owner=None
    contacts=queue.Queue(maxsize=2)
    def on_contact(msg):
        try:
            event=json.loads(msg.data)
            if owner is not None and fresh_event(event,time.monotonic()):
                contacts.put_nowait(event)
        except (ValueError,TypeError,queue.Full):
            pass
    node.create_subscription(String,'/hardware/gripper_contact',on_contact,1)

    def clear_contacts():
        while True:
            try:contacts.get_nowait()
            except queue.Empty:return

    async def forward_contacts(ws):
        while owner is ws:
            try:event=contacts.get_nowait()
            except queue.Empty:
                await asyncio.sleep(.01)
                continue
            if fresh_event(event,time.monotonic()):
                await ws.send(json.dumps(event))

    async def http(path, headers):
        if headers.get('Upgrade','').lower()=='websocket':
            return None
        if path!='/':
            return HTTPStatus.NOT_FOUND,[],b'Not found'
        return HTTPStatus.OK,[('Content-Type','text/html; charset=utf-8'),('Cache-Control','no-store')],html

    async def handler(ws):
        nonlocal owner
        contact_task=None
        try:
            auth=json.loads(await asyncio.wait_for(ws.recv(),5))
            if auth.get('type')!='auth' or not secrets.compare_digest(str(auth.get('token','')),token) or owner is not None:
                await ws.send(json.dumps({'ok':False,'error':'authentication failed or controller already connected'})); return
            clear_contacts()
            owner=ws
            await ws.send(json.dumps({'ok':True,'backend':'mock'}))
            async for raw in ws:
                try:
                    data=json.loads(raw)
                    kind=data.get('type')
                    if kind=='ping':
                        await ws.send(json.dumps(dict(type='pong',server_time=time.time(),client_time=data['client_time'])))
                    elif kind=='input':
                        parse_packet(data['packet'])
                        if status.get('backend')!='mock' or time.monotonic()-status.get('_received',0)>0.5:
                            raise ValueError('fresh mock backend not available')
                        publisher.publish(String(data=json.dumps(data['packet'])))
                    elif kind=='haptics':
                        if data.get('enabled') is True and contact_task is None:
                            clear_contacts()
                            contact_task=asyncio.create_task(forward_contacts(ws))
                        await ws.send(json.dumps(dict(type='haptics',ok=True)))
                    elif kind=='status':
                        await ws.send(json.dumps(dict(type='status',status=status)))
                    elif kind in clients:
                        if status.get('backend')!='mock' or time.monotonic()-status.get('_received',0)>0.5:
                            raise ValueError('fresh mock backend not available')
                        client=clients[kind]
                        if not client.service_is_ready():
                            raise ValueError('mock service not ready')
                        future=client.call_async(Trigger.Request())
                        deadline=time.monotonic()+2
                        while not future.done() and time.monotonic()<deadline:
                            await asyncio.sleep(0.01)
                        if not future.done():
                            raise ValueError('service timeout')
                        reply=future.result()
                        await ws.send(json.dumps(dict(type=kind,ok=reply.success,message=reply.message)))
                    else:
                        raise ValueError('unknown message type')
                except (ValueError,KeyError,TypeError) as exc:
                    await ws.send(json.dumps(dict(ok=False,error=str(exc))))
        except (websockets.ConnectionClosed,asyncio.TimeoutError,ValueError):
            pass
        finally:
            if owner is ws:
                owner=None
                clear_contacts()
            if contact_task is not None:
                contact_task.cancel()
                with contextlib.suppress(asyncio.CancelledError,websockets.ConnectionClosed):
                    await contact_task

    async def serve():
        async with websockets.serve(handler,args.host,args.port,ssl=context,
                                    max_size=4096,max_queue=1,process_request=http):
            node.get_logger().info(f'Mock WebXR endpoint ready on {args.host}:{args.port}')
            while rclpy.ok():
                await asyncio.sleep(0.1)
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    finally:
        if rclpy.ok():
            rclpy.shutdown()
        thread.join(timeout=2)
        node.destroy_node()
