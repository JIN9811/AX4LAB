"""Observation geometry/settling; motion uses the common MoveIt transaction."""
import time
import moveit_motion
from moveit_motion import pose, request, move_goal, confirm_stopped


def execute(self,target,right,side="left",plan_request=None):
    if plan_request is not None:goal=move_goal(plan_request)
    elif hasattr(self,'prepare_observation_goal'):goal=self.prepare_observation_goal(target,side)
    else:goal=move_goal(request(target,side))
    return moveit_motion.run_action(self,self.move,goal,right,
                                   description='observation move',server_timeout=1.)


def wait_settled(read_state,cancelled,poll,unchanged=None,*,for_capture=True):
    """Reserve the camera dwell for captures. Require fresh feedback for handoffs."""
    window, interval = (.4, .08) if for_capture else (.08, .02)
    stamp = None
    unchanged=unchanged or {}
    end=time.monotonic()+4;stable=None;previous=None
    while time.monotonic()<end:
        if cancelled():raise RuntimeError('Canceled')
        state,q=read_state()
        if state.get('fault') or state.get('hold_requested') or not state.get('enabled') or not state.get('gravity_ready'):
            raise RuntimeError('Owner not ready during settling')
        if any(abs(q[k]-v)>.02 for k,v in unchanged.items()):raise RuntimeError('Other arm moved during settling')
        if any(state.get('tracking',{}).values()):
            stable=None;previous=None;poll(interval);continue
        if not for_capture:
            current = state['timestamp']
            if stamp is not None and current <= stamp:
                poll(interval);continue
            stamp = current
        if previous is not None and max(abs(q[k]-previous[k]) for k in q)<.003:
            if stable is None:stable=time.monotonic()
            if time.monotonic()-stable>window:return
        else:stable=None
        previous=q;poll(interval)
    raise RuntimeError('Arm did not settle for capture' if for_capture else 'Arm did not settle for handoff')


def capture_command(root,python,side,status,output):
    if side not in ('left','right'):raise ValueError('Unknown arm')
    return [str(python),str(root/'tools/grasp_capture.py'),'--side',side,'--status-file',str(status),'--output',str(output)]
