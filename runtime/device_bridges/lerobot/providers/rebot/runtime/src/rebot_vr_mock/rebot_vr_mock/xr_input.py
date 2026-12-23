"""Translate complete XRoboToolkit Quest frames to the existing mock protocol.

Wire schema: XR-Robotics/XRoboToolkit-Unity-Client-Quest, TrackingData.cs.
Positions are metres, quaternion is xyzw in its exported right-handed frame.
The upstream Quest app does not export per-controller tracking confidence.
This adapter is therefore limited to the mock graph.
"""
import json
import math
import asyncio
from .mapping import parse_packet
from .control import INPUT_TIMEOUT_S


async def initialize_mock_session(ws, token):
    """Every connection starts in acknowledged HOLD, including crash recovery."""
    await ws.send(json.dumps({'type': 'auth', 'token': token}))
    reply = json.loads(await asyncio.wait_for(ws.recv(), 5))
    if reply.get('ok') is not True or reply.get('backend') != 'mock':
        raise RuntimeError(f'mock authentication failed: {reply}')
    await ws.send(json.dumps({'type': 'reset'}))
    reply = json.loads(await asyncio.wait_for(ws.recv(), 5))
    if reply.get('ok') is not True or reply.get('type') != 'reset':
        raise RuntimeError(f'mock startup reset failed: {reply}')


class FrameDecoder:
    def __init__(self, device_id=None):
        self.device_id = device_id
        self.last_source_stamp_ns = 0
        self.last_receipt_mono = -math.inf
        self.sequence = 0
        self.buttons_ready = False
        self.previous_buttons = (False, False)
        self.valid = False
        self.reason = 'waiting for Quest controller frames'

    def _packet(self, side, now):
        self.sequence = max(self.sequence + 1, int(now * 1e9))
        return {'type': 'input', 'packet': dict(side=side, seq=self.sequence,
            timestamp=now, tracking_valid=False, grip=False, trigger=0.0,
            position=[0, 0, 0], quaternion=[0, 0, 0, 1], frame='webxr')}

    def invalidate(self, now, reason):
        was_valid = self.valid
        self.valid = self.buttons_ready = False
        self.previous_buttons = (False, False)
        self.reason = reason
        messages = [self._packet(s, now) for s in ('left', 'right')]
        if was_valid:
            messages.append({'type': 'reset'})
        return messages

    def expire(self, now, *, now_mono):
        if self.valid and now_mono - self.last_receipt_mono > INPUT_TIMEOUT_S:
            return self.invalidate(now, 'controller stream expired; release grips and reactivate')
        return []

    def feed(self, device_id, raw, now, *, now_mono, receipt_mono):
        if self.device_id is not None and device_id != self.device_id:
            return []
        try:
            queue_age = now_mono - receipt_mono
            if not all(math.isfinite(v) for v in (now, now_mono, receipt_mono)) or not 0 <= queue_age <= INPUT_TIMEOUT_S:
                raise ValueError('SDK callback expired in local queue')
            envelope = json.loads(raw)
            value = envelope['value']
            value = json.loads(value) if isinstance(value, str) else value
            stamp_ns = value['timeStampNs']
            if type(stamp_ns) is not int or stamp_ns <= 0:
                raise ValueError('invalid Quest timestamp')
            # Compare source stamps only to one another, never to the PC clock.
            # UR_ros2 _xr_is_fresh uses source updates + host monotonic time.
            if stamp_ns <= self.last_source_stamp_ns:
                return self.expire(now, now_mono=now_mono)
            # Quest 1.0.1 reports Input=2 whenever a hand visual is visible,
            # even while real controllers transmit buttons and valid poses.
            # Require actual Controller payload below, never hand skeleton data.
            if value.get('Input') not in (1, 2) or value.get('appState', {}).get('focus') is not True:
                raise ValueError('Quest app unfocused or controller input disabled')
            hands = value['Controller']
            messages = []
            for side in ('left', 'right'):
                hand = hands[side]
                pose = [float(x) for x in hand['pose'].split(',')]
                grip, trigger = float(hand['grip']), float(hand['trigger'])
                if len(pose) != 7 or not 0 <= grip <= 1 or not 0 <= trigger <= 1:
                    raise ValueError('invalid controller pose or buttons')
                # A status field, if added by upstream, must not be ignored.
                if 'status' in hand and hand['status'] not in (1, 3):
                    raise ValueError('controller tracking invalid')
                m = self._packet(side, now)
                m['packet'].update(timestamp=now-queue_age, source_timestamp_ns=stamp_ns,
                                   tracking_valid=True, grip=grip > 0.9,
                                   trigger=trigger, position=pose[:3], quaternion=pose[3:])
                parse_packet(m['packet'])
                messages.append(m)
            # Separate optional recording controls; never reinterpret motor/mode buttons.
            axis = hands['left'].get('axisX')
            if type(axis) in (int, float) and math.isfinite(axis) and -1 <= axis <= 1:
                messages[0]['packet']['record_axis'] = axis
            buttons = (hands['left']['primaryButton'], hands['left']['secondaryButton'])
            if any(type(b) is not bool for b in buttons):
                raise ValueError('invalid mode buttons')
            gap = receipt_mono - self.last_receipt_mono > INPUT_TIMEOUT_S
            prefix = []
            if gap:
                prefix = self.invalidate(now, 'receive gap; explicit reactivation required') if self.valid else []
                self.buttons_ready = False
            if buttons == (False, False):
                self.buttons_ready = True
            x, y = buttons
            old_x, old_y = self.previous_buttons
            if y and not old_y:
                messages.append({'type': 'reset'})
            elif self.buttons_ready and x and not old_x and not any(m['packet']['grip'] for m in messages):
                messages.append({'type': 'arm'})
            self.previous_buttons = buttons
            self.last_source_stamp_ns, self.last_receipt_mono = stamp_ns, receipt_mono
            self.valid = True
            self.device_id = device_id
            self.reason = 'receiving Quest controller frames (mock only)'
            return prefix + messages
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError) as exc:
            return self.invalidate(now, str(exc))
