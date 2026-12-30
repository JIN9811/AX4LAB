"""Prepare a single contact stroke during the authored observation move."""
from concurrent.futures import Future
import json
import threading
import time

from sensor_msgs.msg import JointState
from std_msgs.msg import String
from grasp_pick import PickMixin
from held_route_bridge import environment_snapshot
from mtc_contact import plan, plan_retreat
from moveit_motion import rviz_planning_scaling
from printer_wrist_bed import ROOT, _checked_layout
from rebot_tasks.contact import STROKE, validate_contact


class _PlanningView:
    """Use the hinted arm without changing the search worker's active arm."""
    pick_cartesian = PickMixin.pick_cartesian

    def __init__(self, node, side):
        self.node, self.side, self.events = node, side, []

    def __getattr__(self, name):
        return getattr(self.node, name)

    def log(self, event, **fields):
        self.events.append((event, fields))


class ContactPreparation:
    def __init__(self, node, group):
        self.node = node
        self.hint = self.pending = None
        self.lock = threading.Lock()
        node.create_subscription(String, '/grasp_search/contact_hint', self.arm, 1, callback_group=group)
        node.create_subscription(JointState, '/planning/trajectory_endpoint', self.endpoint, 1, callback_group=group)

    def arm(self, msg):
        try:
            p = validate_contact(STROKE, json.loads(msg.data))
        except (TypeError, ValueError, KeyError):
            return
        if p['operation']=='run' and p.get('direct_retreat') and p['frame']=='printer_'+p['arm']:
            with self.lock:
                self.hint = (p, time.monotonic())

    def endpoint(self, msg):
        with self.lock:
            if not self.hint:
                return
            p, stamp = self.hint
            if time.monotonic()-stamp > 30:
                self.hint = None
                return
            target = dict(zip(msg.name, msg.position))
            if set(target) != {f"{p['arm']}_joint{i}" for i in range(1,7)}:
                return
            self.hint = None
            future = Future()
            self.pending = p, target, future, time.monotonic()
        threading.Thread(target=self.prepare,args=(future,p,target),daemon=True,name='contact-prep').start()

    def prepare(self, future, p, target):
        try:
            view = _PlanningView(self.node,p['arm'])
            layout = _checked_layout(ROOT,p['frame'])
            _, joints = self.node.motor_feedback()
            joints.update(target)
            if p['width_mm']:
                for i in (1,2):
                    joints[f"{p['arm']}_gripper_joint{i}"] = p['width_mm']/2000.
            scene = self.node.route_scene()
            scale = rviz_planning_scaling()
            entry, grid = plan(view,p,joints,layout,paired=True,preparing=True)
            exit_path = plan_retreat(view,p,joints,grid,True,layout,preparing=True)
            future.set_result((layout,joints,scene,scale,view.events,(entry,grid,exit_path)))
        except Exception as exc:
            future.set_exception(exc)

    def take(self,p,joints,layout,scene):
        with self.lock:
            self.hint = None
            item, self.pending = self.pending, None
        if not item or item[0] != p or scene is None:
            return None
        _, target, future, started = item
        if any(abs(joints[k]-v)>1.e-4 for k,v in target.items()):
            return None
        try:
            ready = future.done()
            saved, start, prior, scale, events, motion = future.result(timeout=15.)
            if (any(saved.get(k)!=layout.get(k) for k in ('revision','bed_revision'))
                    or scale != rviz_planning_scaling()
                    or any(abs(joints[k]-v)>.001 for k,v in start.items() if k not in target)
                    or environment_snapshot(prior)!=environment_snapshot(scene)
                    or prior.allowed_collision_matrix!=scene.allowed_collision_matrix
                    or prior.robot_state.attached_collision_objects!=scene.robot_state.attached_collision_objects):
                self.node.log('CONTACT_PREP_CHANGED')
                return None
            for event, fields in events:
                self.node.log(event,**fields)
            self.node.log('CONTACT_PREP_USED',ready_at_capture=ready,elapsed_s=time.monotonic()-started)
            return motion
        except Exception as exc:
            self.node.log('CONTACT_PREP_MISS',reason=str(exc))
            return None
