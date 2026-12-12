"""Output-only contracts for following the unchanged mock controller graph."""
import math
from .hardware_hold import BOUNDS
from .gripper_width import model_span, open_position
from .gripper_coordinates import motor_to_finger, finger_to_motor
SIDES=('left','right')

def canonical_gripper(position):
    """Validate continuous gripper radians; never discard mechanical turns."""
    if not math.isfinite(position):raise ValueError('Non-finite gripper encoder')
    return position

def recovery_step(previous, candidate, bounds=BOUNDS):
    if len(previous)!=len(bounds) or len(candidate)!=len(bounds):return False
    for old,new,(lo,hi) in zip(previous,candidate,bounds):
        if not math.isfinite(old) or not math.isfinite(new):return False
        if old<lo:
            if new<old-1e-9 or new>hi:return False
        elif old>hi:
            if new>old+1e-9 or new<lo:return False
        elif not lo<=new<=hi:return False
    return True

def correct_recovery_step(previous,candidate,bounds=BOUNDS):
    """Snap <=1e-4 rad numerical excursions inward; never widen motor limits."""
    if len(previous)!=len(bounds) or len(candidate)!=len(bounds):return None
    corrected=[]
    for old,new,(lo,hi) in zip(previous,candidate,bounds):
        if not all(math.isfinite(v) for v in (old,new,lo,hi)) or lo>hi:return None
        value=min(max(new,min(old,lo)),max(old,hi))
        if abs(value-new)>1e-4:return None
        corrected.append(value)
    return corrected

class OutputLease:
    def __init__(self):
        self.mode='HOLD';self.allowed={s:False for s in SIDES}
        self.status_time=-math.inf;self.reference_time=-math.inf
        self.values={};self.seen_hold=False;self.ready_to_enable=False
    def status(self,mode,allowed,stamp):
        self.mode=mode;self.allowed={s:allowed.get(s) is True for s in SIDES};self.status_time=stamp
        if mode=='HOLD':self.seen_hold=True
        self.ready_to_enable=self.seen_hold and mode=='TELEOP'
    def reference(self,values,stamp,recovery_from=None,active_sides=None):
        targets={}
        for side in SIDES:
            # Idle planning controllers may retain a different measured seed.
            # They must neither veto another arm nor become output targets.
            if active_sides is not None and side not in active_sides:continue
            q=list(values[side])
            if len(q)!=7 or not all(math.isfinite(v) for v in q):raise ValueError('Invalid reference')
            arm_valid=all(lo<=v<=hi for v,(lo,hi) in zip(q[:6],BOUNDS))
            if recovery_from is not None:
                old=recovery_from.get(side,[])
                corrected=correct_recovery_step(old,q[:6])
                if corrected is not None:q[:6]=corrected
                arm_valid=corrected is not None and recovery_step(old,q[:6])
            if not arm_valid or not motor_to_finger(side,0.)<=q[6]<=motor_to_finger(side,model_span(side)):
                raise ValueError('Reference outside model limits or moving farther outside')
            # Invert measured/model coordinates, retaining the calibrated command cap.
            opening=min(open_position(side),finger_to_motor(side,q[6]))
            targets[side]=tuple(q[:6])+(opening,)
        self.values=targets;self.reference_time=stamp
    def goal(self,side,now):
        if not (self.ready_to_enable and self.allowed[side] and
                0<=now-self.status_time<=.5 and 0<=now-self.reference_time<=.1):return None
        return self.values.get(side)
