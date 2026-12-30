"""Leased contact controller for PhysicalExecution. Never opens a CAN interface."""
import json
from pathlib import Path
import sys
import threading
import time
import uuid
from rcl_interfaces.msg import SetParametersResult
from rcl_interfaces.srv import SetParameters
from std_msgs.msg import String
from force_control import ContactLoop

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'console'))
from rebot_tasks.contact import validate_contact


class ForceExecution:
    def __init__(self, node, validate_start):
        self.n = node
        self.validate_start = validate_start
        self.samples = {}
        self.feedback_ready = threading.Condition(node.lock)
        self.loop = self.ident = None
        self.result = {}
        node.create_subscription(String, '/hardware/joint_torque', self.feedback, 1, callback_group=node.group)
        node.create_service(SetParameters, '/planning/force_motion', self.request, callback_group=node.group)

    def feedback(self, msg):
        samples = json.loads(msg.data)
        with self.feedback_ready:
            # Arms can arrive separately and reentrant callbacks can finish out of order.
            now = time.time()
            for side, sample in samples.items():
                if side not in ('left', 'right') or not isinstance(sample, dict):
                    continue
                stamp = sample.get('stamp')
                if isinstance(stamp, (float, int)) and self.samples.get(side, {}).get('stamp', 0.) < stamp <= now:
                    self.samples[side] = sample
            self.feedback_ready.notify_all()

    def request(self, req, res):
        result = SetParametersResult()
        try:
            [arg] = req.parameters
            data = json.loads(arg.value.string_value)
            op = data['op']
            if op == 'start':
                # Grid validation and cold loading of joint limits can be expensive.
                # Keep the feedback subscriber and the servo timer runnable.
                p = validate_contact(data['kind'], data['params'])
                loop = ContactLoop(p,data['grid'],data['projection'],data.get('depth_rows'),
                                   data.get('jaw_rows'),data.get('leveling'))
                if p.get('level_sweep') and p['frame'].startswith('printer_') and loop.depth_rows is None:
                    raise ValueError('Missing fingertip feedback for level sweep')
            with self.feedback_ready:
                if op == 'start':
                    self.start(data, p, loop)
                elif not self.ident or data['id'] != self.ident or data['token'] != self.token:
                    raise ValueError('Unknown contact run')
                elif op == 'cancel' and self.loop:
                    self.end('Contact motion canceled')
                elif op not in ('poll','cancel'):
                    raise ValueError('Invalid contact request')
                self.checked = time.monotonic()
                result.reason = json.dumps(dict(self.result, id=self.ident))
                result.successful = True
        except (KeyError,TypeError,ValueError,RuntimeError) as exc:
            result.reason = str(exc)
        res.results = [result]
        return res

    def start(self, data, p, loop):
        n = self.n
        side = p['arm']
        frame = 'object-scan:' + data['token']
        # Wait only before tare, without holding the controller lock or issuing
        # targets. Recheck ownership and the live start after the wait.
        ready_at = time.time()

        def fresh():
            stamp = self.samples.get(side, {}).get('stamp', 0.)
            return stamp >= ready_at and 0 <= time.time() - stamp < .1

        if not self.feedback_ready.wait_for(fresh, timeout=.3):
            raise ValueError('Stale joint torque feedback before tare')
        if p['operation'] != 'run' or not n.scan_lease.allows(frame,time.monotonic()):
            raise ValueError('No active task lease')
        if (self.loop or n.reserved or n.gripper_reserved or any(n.active.values())
                or n.replay.busy or n.replay_validating or not n.ready(frame)
                or side in n.output.get('released_sides',[]) or n.output.get('force_control_version') != 1):
            raise ValueError('Force motion requires an idle, enabled planning owner')
        self.validate_start([f'{side}_joint{i}' for i in range(1,7)],loop.q[0,0].tolist(),n.held)
        loop.update(self.samples.get(side),time.time())
        self.token, self.ident = data['token'], uuid.uuid4().hex
        self.settling = None
        self.loop, self.side, self.result = loop, side, loop.status()
        n.reserved.add(side)
        n.recovery_frames[side] = frame
        n.active[side] = True

    def end(self, error=None):
        n,side = self.n,self.side
        self.result = self.loop.status()
        if error:
            self.result.update(phase='failed',reason=error,interrupted=True)
            n.planning_cancel_ids[side] = uuid.uuid4().hex
        self.loop = None
        n.active[side] = False
        n.reserved.discard(side)
        n.recovery_frames.pop(side,None)

    def tick(self):
        if not self.loop:
            return {}
        n,side = self.n,self.side
        now = time.monotonic()
        frame = n.recovery_frames.get(side,'')
        try:
            if (not n.active[side] or not n.ready(frame) or now-self.checked > .5
                    or side in n.output.get('released_sides',[])
                    or not n.scan_lease.allows(frame,now)):
                raise ValueError('Force motion lost its controller or task lease')
            q = self.loop.update(self.samples.get(side),time.time())
            if self.loop.phase in ('done','failed'):
                # Leave the exact hover setpoint on the ordinary interpolator
                # until its accepted-target ACK, before starting the retreat.
                if self.settling is None:
                    self.settling = now
                if now-self.settling > 2.:
                    raise ValueError('Contact hover target was not acknowledged')
                if now-self.settling > .08 and all(
                        abs(n.held[f'{side}_joint{i}']-v)<1.e-4 for i,v in enumerate(q,1)):
                    self.end()
                    return {}
            else:
                self.result = self.loop.status()
            return {side:{'q':q.tolist(),'stamp':self.samples[side]['stamp']}}
        except (KeyError,TypeError,ValueError) as exc:
            self.end(str(exc))
        return {}
