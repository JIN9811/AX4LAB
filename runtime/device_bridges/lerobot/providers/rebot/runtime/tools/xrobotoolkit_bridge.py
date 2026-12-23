"""Official XRoboToolkit SDK -> authenticated mock-only WebSocket bridge."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/rebot_vr_mock'))
import websockets
from rebot_vr_mock.xr_input import FrameDecoder, initialize_mock_session
from rebot_vr_mock.xr_sdk import SDKReader
from rebot_vr_mock.gripper_haptics import HapticSender
from rebot_vr_mock.side_identity import CONTROLLER_TO_ARM


async def run(args):
    endpoint = urlsplit(args.url)
    if endpoint.scheme != 'ws' or endpoint.hostname not in ('localhost', '127.0.0.1'):
        raise ValueError('adapter accepts only a loopback WebSocket endpoint')
    token = Path(args.token_file).read_text().strip() if args.token_file else os.environ.get('REBOT_VR_TOKEN', '')
    if not token:
        raise ValueError('provide --token-file or REBOT_VR_TOKEN')
    decoder = FrameDecoder(args.device_id)
    reader = SDKReader(args.sdk)
    reader.start()
    haptics=HapticSender(reader.send_haptic_json,
        lambda:decoder.device_id if decoder.valid and time.monotonic()-decoder.last_receipt_mono<=.2 else None,
        {arm:hand for hand,arm in CONTROLLER_TO_ARM.items()})
    try:
        async with websockets.connect(args.url, max_queue=4) as ws:
            await initialize_mock_session(ws, token)
            await ws.send(json.dumps(dict(type='haptics',enabled=True)))
            print('Authenticated mock bridge. Waiting for Quest; no automatic activation.', flush=True)

            async def replies():
                async for message in ws:
                    value = json.loads(message)
                    if value.get('type') == 'gripper_contact':
                        haptics.submit(value)
                    elif value.get('type') in ('arm', 'reset') or value.get('ok') is False:
                        print('Mock response:', value, flush=True)

            receiver = asyncio.create_task(replies())
            last_report = 0
            try:
                while not receiver.done():
                    messages = []
                    for item in reader.inbox.take():
                        if item[0] == 'event':
                            event = item[1]
                            event_device = item[2] if len(item) > 2 else None
                            print('SDK event:', item[1:], flush=True)
                            if event == 8 or (event == 32 and event_device in (None, decoder.device_id)):
                                messages += decoder.invalidate(time.time(), 'SDK device/service disconnected')
                            continue
                        _, device, raw, receipt_wall, receipt_mono = item
                        # Keep callback age through queueing; SDK source stamps
                        # identify updates but belong to a different clock.
                        messages += decoder.feed(device, raw, time.time(),
                            now_mono=time.monotonic(), receipt_mono=receipt_mono)
                    messages += decoder.expire(time.time(), now_mono=time.monotonic())
                    for message in messages:
                        if message['type'] == 'input':
                            packet = message['packet']
                            packet['side'] = CONTROLLER_TO_ARM[packet['side']]
                        await ws.send(json.dumps(message))
                    if time.monotonic() - last_report > 5:
                        print(decoder.reason, flush=True)
                        last_report = time.monotonic()
                    await asyncio.sleep(0.005)
                await receiver
            finally:
                try:
                    await ws.send(json.dumps({'type': 'reset'}))
                except websockets.ConnectionClosed:
                    pass
                receiver.cancel()
    finally:
        if haptics.close():
            reader.close()
        else:
            # Native SDK has no RPC deadline. Never deinit underneath its worker.
            print('Haptic SDK call still blocked; native cleanup deferred to process exit.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', required=True)
    parser.add_argument('--token-file')
    parser.add_argument('--url', default='ws://localhost:8766')
    parser.add_argument('--device-id')
    try:
        asyncio.run(run(parser.parse_args()))
    except KeyboardInterrupt:
        pass
