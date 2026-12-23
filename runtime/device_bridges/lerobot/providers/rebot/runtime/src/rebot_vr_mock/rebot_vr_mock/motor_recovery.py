"""One-shot per-joint recovery inside the existing CAN owner.

No sleeps, reads, disable commands or second writer. The owner supplies fresh
measured positions and kernel-timestamped type-2 reports between normal ticks.
"""
import copy
import math
import time
import uuid


class MotorRecovery:
    ACTIVE = {'PREFLIGHT', 'WAIT_CLEAR', 'PREPARED', 'WAIT_RUNNING', 'VERIFYING'}

    def __init__(self, persist, restored=None, *, clock=time.monotonic, wall=time.time):
        self.persist = persist
        self.clock, self.wall = clock, wall
        restored = restored or {}
        self.incident = copy.deepcopy(restored.get('incident'))
        self.attempted = set(restored.get('attempted', []))
        self.state = dict(busy=False, phase='IDLE', message='', incident_id='', attempt_id='',
                          side='', motor_id=None, homing_allowed=False)
        if restored.get('status'):
            self.state.update(restored['status'])
            if self.state['busy']:
                self.state.update(busy=False, phase='FAILED', message='Owner restarted; attempt will not resume', homing_allowed=False)
        self.motor = self.session = None
        self.reporting = self.enabled = False
        self.cancel_requested = False
        self.history = []
        self.deadline = self.since = 0.

    def status(self):
        return dict(self.state)

    def persistent(self):
        return copy.deepcopy(dict(incident=self.incident, attempted=sorted(self.attempted), status=self.state))

    def note_fault(self, side, motor_id, flags):
        if self.incident is None:
            self.motor = self.session = None
            self.enabled = False
            self.incident = dict(id=uuid.uuid4().hex, side=side, motor_id=motor_id, flags=flags, timestamp=self.wall())
        elif (side, motor_id) != (self.incident['side'], self.incident['motor_id']):
            self.incident['blocked_reason'] = 'More than one motor fault in this incident'
            if self.state['busy']: self.fail(self.incident['blocked_reason'])
        elif self.enabled and flags:
            if self.session is not None: self.session.isolated.add(motor_id)
            self.fail('New motor fault after reactivation')
        self.persist(self.persistent())

    def start(self):
        if self.state['busy']:
            return self.status()  # Delayed/repeated service requests never repeat commands.
        if not self.incident: raise RuntimeError('No structured motor fault incident')
        if self.incident['id'] in self.attempted: raise RuntimeError('This incident was already attempted')
        if self.incident.get('blocked_reason'): raise RuntimeError(self.incident['blocked_reason'])
        if self.incident['side'] not in ('left', 'right') or self.incident['motor_id'] not in range(1, 7):
            raise RuntimeError('Recovery requires one arm joint 1 through 6')
        if self.incident['flags'] not in (2, 16, 18): raise RuntimeError('Motor fault is not recoverable')
        self.attempted.add(self.incident['id'])
        self.state.update(busy=True, phase='PREFLIGHT', message='Checking stopped stationary motor',
                          incident_id=self.incident['id'], attempt_id=uuid.uuid5(uuid.NAMESPACE_URL, 'motor-recovery:'+self.incident['id']).hex,
                          side=self.incident['side'], motor_id=self.incident['motor_id'], homing_allowed=False)
        self.motor = self.session = None
        self.reporting = self.enabled = False
        self.cancel_requested = False
        self.history = []
        self.deadline = self.clock() + 3.
        try: self.persist(self.persistent())
        except Exception:
            self.state.update(phase='FAILED', message='Cannot persist recovery attempt')
            raise
        return self.status()

    def _stop_reporting(self):
        if self.reporting and self.motor is not None:
            self.reporting = False
            try: self.motor.robstride_set_active_report(False)
            except Exception: pass  # No control/torque lifecycle operation on cleanup.

    def fail(self, message):
        self.state.update(phase='FAILED', message=str(message), homing_allowed=False)
        self._stop_reporting()

    def cancel(self):
        if self.state['busy']:
            if self.state['phase'] not in ('FAILED', 'CANCELED'):
                self.state.update(phase='CANCELED', message='Recovery canceled; existing support retained')
            self.state['homing_allowed'] = False
            self._stop_reporting()
            self.persist(self.persistent())
        return self.status()

    def finish(self):
        if self.state['phase'] in self.ACTIVE: self.cancel()
        self.state.update(busy=False, homing_allowed=False)
        self._stop_reporting()
        # A future hardware fault after successful recovery is a new incident.
        if self.state['phase'] == 'READY': self.incident = None
        self.persist(self.persistent())
        return self.status()

    def _stationary(self, now, position):
        if self.history and now-self.history[-1][0] > .1: self.history.clear()
        self.history.append((now, position))
        while len(self.history) > 1 and now-self.history[1][0] >= .5: self.history.pop(0)
        return (now-self.history[0][0] >= .5 and
                max(q for _, q in self.history)-min(q for _, q in self.history) <= .02)

    def tick(self, session, report, measured, sampled, *, support, error='', permit=lambda: True):
        if not self.state['busy'] or self.state['phase'] not in self.ACTIVE: return
        if self.cancel_requested or not permit(): self.cancel(); return
        try:
            now, wall = self.clock(), self.wall()
            if error: raise RuntimeError(error)
            if now >= self.deadline: raise RuntimeError('Recovery feedback/stability deadline exceeded')
            if session is None or len(session.touched) != 6 or session.target is None:
                raise RuntimeError('Existing live HOLD session required')
            mid = self.state['motor_id']; index = mid-1
            if session.isolated - {mid}: raise RuntimeError('More than one isolated motor')
            if len(measured) != 6 or not all(math.isfinite(q) for q in measured) or not 0 <= now-sampled <= .1:
                raise RuntimeError('Fresh measured positions required')
            if not math.isfinite(support) or abs(support) > (36. if mid <= 3 else 14.):
                raise RuntimeError('Valid current gravity support required')
            self.session, self.motor = session, session.reader.motors[index]
            if not self.reporting:
                self.motor.robstride_set_active_report(True); self.reporting = True
            fresh = report and 0 <= wall-report.get('received', float('-inf')) < .1
            if not fresh: return
            flags, mode, temperature = report.get('flags'), report.get('mode'), report.get('temperature')
            if flags not in (0, 2, 16, 18) or not isinstance(temperature, (int, float)) or not math.isfinite(temperature) or not 0 <= temperature < 60.:
                raise RuntimeError('Unsafe motor flags or temperature')
            phase = self.state['phase']
            if phase == 'PREFLIGHT':
                if mode != 0: raise RuntimeError('Motor must report confirmed STOPPED mode0')
                if not self._stationary(now, measured[index]): return
                if self.cancel_requested or not permit(): self.cancel(); return
                if not 0 <= self.clock()-sampled <= .1: raise RuntimeError('Position became stale before clear')
                self.since = wall
                self.motor.clear_error()
                self.state.update(phase='WAIT_CLEAR', message='Waiting for new stopped fault-free clear acknowledgment')
                self.deadline = now+1.
            elif phase == 'WAIT_CLEAR':
                if mode != 0: raise RuntimeError('Motor changed mode before enable')
                if flags or report['received'] <= self.since: return
                # Preload measured pose and valid support while still stopped.
                self.position = measured[index]
                session.target[index] = self.position
                session.velocity_target[index] = 0.
                session.feedforward[index] = support
                session.send_control(index, (self.position, 0., *session.gains[index], support))
                self.state.update(phase='PREPARED', message='Measured-position support prepared; awaiting next control tick')
            elif phase == 'PREPARED':
                if mode != 0 or flags: raise RuntimeError('Stopped fault-free confirmation lost before enable')
                if abs(measured[index]-self.position) > .02: raise RuntimeError('Motor moved before enable')
                # This separate tick gives Stop/config-OFF a chance to cancel.
                self.position = measured[index]
                session.target[index] = self.position
                session.feedforward[index] = support
                session.send_control(index, (self.position, 0., *session.gains[index], support))
                self.since = wall
                if self.cancel_requested or not permit(): self.cancel(); return
                if not 0 <= self.clock()-sampled <= .1: raise RuntimeError('Position became stale before enable')
                self.enabled = True
                session.isolated.discard(mid)
                self.motor.enable()
                session.feedforward[index] = support
                session.send_control(index, (self.position, 0., *session.gains[index], support))
                self.state.update(phase='WAIT_RUNNING', message='Waiting for new RUNNING fault-free acknowledgment')
                self.deadline = now+1.
                self.history.clear()
            else:
                if flags:
                    session.isolated.add(mid)
                    raise RuntimeError('Motor fault after enable')
                if abs(measured[index]-self.position) > .02: raise RuntimeError('Motor moved during support verification')
                if mode != 2 or report['received'] <= self.since: return
                if phase == 'WAIT_RUNNING':
                    self.state.update(phase='VERIFYING', message='Verifying stable measured-position support')
                    self.deadline = now+2.
                session.feedforward[index] = support
                if self._stationary(now, measured[index]):
                    self.state.update(phase='READY', message='Recovered motor support verified; scoped home permitted', homing_allowed=True)
                    self._stop_reporting()
                    self.persist(self.persistent())
        except Exception as exc:
            self.fail(str(exc))
            self.persist(self.persistent())
