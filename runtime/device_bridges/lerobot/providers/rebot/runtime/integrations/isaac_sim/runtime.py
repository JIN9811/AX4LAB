"""Kit-owned physics stepping with ROS actions; never imports a hardware driver."""
import json
import math
import os
import time
from functools import partial

from trajectory import Path
from scene_setup import DOMAIN, STATE


class Runtime:
    def __init__(self, snapshot, limits, home):
        import rclpy
        from rclpy.context import Context
        from rclpy.node import Node
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.action import ActionServer
        from rclpy.callback_groups import ReentrantCallbackGroup
        from sensor_msgs.msg import JointState
        from rosgraph_msgs.msg import Clock
        from std_msgs.msg import String
        from control_msgs.action import FollowJointTrajectory as FJT
        from geometry_msgs.msg import PoseStamped
        from std_srvs.srv import SetBool
        from isaacsim.core.experimental.prims import Articulation
        import omni.physx, omni.kit.app, omni.timeline
        import carb.eventdispatcher
        if os.environ.get('ROS_DOMAIN_ID') != str(DOMAIN):
            raise RuntimeError('Isaac execution requires isolated ROS_DOMAIN_ID=75')
        self.context = Context(); rclpy.init(context=self.context)
        self.node = Node('ax4lab_isaac_execution', context=self.context)
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(self.node)
        self.snapshot, self.limits = snapshot, limits
        from scene_frames import publish
        self.scene_frames = publish(self.node,snapshot)
        self.time = 0.; self.last_step = time.monotonic(); self.last_publish = 0.
        self.actual = {}; self.velocity = {}; self.target = dict(home)
        self.active = {}; self.reserved = set(); self.error = None; self.physics_pending = False
        self.arms = {}; self.servers = []; self.closed = False
        self.timeline = omni.timeline.get_timeline_interface()
        self.time = float(self.timeline.get_current_time())
        self.state_pub = self.node.create_publisher(JointState, '/joint_states', 10)
        self.target_pub = self.node.create_publisher(JointState, '/isaac/accepted_targets', 10)
        self.clock_pub = self.node.create_publisher(Clock, '/clock', 10)
        self.status_pub = self.node.create_publisher(String, '/isaac/output_status', 10)
        self.specimen_pub = self.node.create_publisher(PoseStamped, '/isaac/specimen_pose', 1)
        # Legacy MTC consumes these names. They exist ONLY in isolated domain 75,
        # and status explicitly identifies simulation; no hardware driver is loaded.
        self.mtc_state_pub = self.node.create_publisher(JointState, '/hardware/joint_states', 10)
        self.mtc_target_pub = self.node.create_publisher(JointState, '/hardware/accepted_targets', 10)
        self.mtc_status_pub = self.node.create_publisher(String, '/hardware/output_status', 10)
        self.group = ReentrantCallbackGroup()
        self.play_service=self.node.create_service(SetBool,'/isaac/play',self.set_play)
        from gripper_commands import install as install_gripper_commands
        self.gripper_services = install_gripper_commands(self)
        from planning_inputs import install as install_planning_inputs
        self.planning_inputs = install_planning_inputs(self)
        for side in ('left', 'right'):
            arm = Articulation('/World/Robot/Geometry/world/'+side+'_base_link')
            self.arms[side] = arm
            if set(arm.dof_names) != {n for n in limits if n.startswith(side+'_')}:
                raise RuntimeError('Imported USD joint names differ from the planner model')
            for kind in ('arm', 'gripper'):
                key = side+'_'+kind
                names = [n for n in arm.dof_names if ('gripper' in n) == (kind == 'gripper')]
                # physical_* is an isolated compatibility action name for existing MTC recordings.
                for prefix in ('', 'physical_'):
                    self.servers.append(ActionServer(self.node, FJT, '/'+prefix+key+'_controller/follow_joint_trajectory',
                        goal_callback=partial(self.accept, key, names),
                        cancel_callback=self.cancel,
                        execute_callback=partial(self.execute, key), callback_group=self.group))
        self.read_state()
        self.target = dict(self.actual)
        self.stop_sub = carb.eventdispatcher.get_eventdispatcher().observe_event(
            event_name=omni.timeline.GLOBAL_EVENT_STOP, on_event=self.physics_stopped,
            observer_name='ax4lab_isaac_execution.physics_stopped')
        self.physics_sub = omni.physx.get_physx_interface().subscribe_physics_step_events(self.step)
        self.update_sub = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(self.update)

    def read_state(self):
        for arm in self.arms.values():
            self.actual.update(zip(arm.dof_names, map(float, arm.get_dof_positions().numpy()[0])))
            self.velocity.update(zip(arm.dof_names, map(float, arm.get_dof_velocities().numpy()[0])))
        if not all(math.isfinite(x) for x in self.actual.values()):
            raise RuntimeError('Non-finite physics feedback')
        self.feedback_wall_time = time.time()

    def path(self, request):
        return Path(request.trajectory.joint_names,
                    [(p.time_from_start.sec+p.time_from_start.nanosec*1e-9, p.positions, p.velocities)
                     for p in request.trajectory.points], self.limits, self.actual)

    def accept(self, key, names, request):
        from rclpy.action import GoalResponse
        try:
            if self.error or self.physics_pending or not self.timeline.is_playing() or time.monotonic()-self.last_step > 1:
                raise ValueError('Simulator is paused or feedback is stale')
            if key in self.reserved or set(request.trajectory.joint_names) != set(names):
                raise ValueError('Controller busy or joint set differs')
            if key.endswith('_arm') and not self.scan_lease.allows(request.trajectory.header.frame_id,time.monotonic()):
                raise ValueError('Arm trajectory does not own the current route reservation')
            stamp = request.trajectory.header.stamp
            if stamp.sec or stamp.nanosec:
                raise ValueError('Scheduled headers unsupported; send a zero stamp')
            if any(p.effort for p in request.trajectory.points):
                raise ValueError('Effort trajectory unsupported')
            extra=request.goal_time_tolerance
            if extra.sec<0 or extra.nanosec>=1000000000:
                raise ValueError('Invalid goal time tolerance')
            path = self.path(request)
            if key.endswith('_gripper'):
                from gripper_commands import validate_trajectory
                validate_trajectory(key.split('_', 1)[0], path.names,
                                    [(0., p.positions, p.velocities) for p in request.trajectory.points])
            for tolerance in list(request.path_tolerance)+list(request.goal_tolerance):
                if tolerance.name not in names or any(not math.isfinite(v) or v < -1 for v in (tolerance.position,tolerance.velocity,tolerance.acceleration)):
                    raise ValueError('Invalid joint tolerance')
                if tolerance.velocity or tolerance.acceleration:
                    raise ValueError('Only position tolerances are supported')
            self.reserved.add(key)
            return GoalResponse.ACCEPT
        except ValueError as exc:
            self.node.get_logger().warning(str(exc))
            return GoalResponse.REJECT

    def cancel(self, handle):
        from rclpy.action import CancelResponse
        return CancelResponse.ACCEPT

    async def execute(self, key, handle):
        from rclpy.task import Future
        from control_msgs.action import FollowJointTrajectory as FJT
        try:
            if self.error or self.physics_pending or not self.timeline.is_playing():
                raise ValueError('Simulation stopped before trajectory execution')
            path = self.path(handle.request)
            future = Future()
            self.active[key] = {'handle':handle, 'path':path, 'future':future, 'start':self.time, 'stable':0.}
            return await future
        except Exception as exc:
            self.reserved.discard(key)
            handle.abort()
            return FJT.Result(error_code=FJT.Result.INVALID_GOAL, error_string=str(exc))

    def finish(self, key, code, message, cancelled=False):
        from control_msgs.action import FollowJointTrajectory as FJT
        active = self.active.pop(key)
        for name in active['path'].names:
            if code != FJT.Result.SUCCESSFUL:
                self.target[name] = self.actual[name]
        handle = active['handle']
        if cancelled: handle.canceled()
        elif code == FJT.Result.SUCCESSFUL: handle.succeed()
        else: handle.abort()
        self.reserved.discard(key)
        active['future'].set_result(FJT.Result(error_code=code, error_string=message))

    def physics_stopped(self, event):
        from control_msgs.action import FollowJointTrajectory as FJT
        # Stop destroys PhysX views; the SDK rebinds them on PHYSICS_READY.
        # In-flight paths must not survive a timeline reset.
        self.physics_pending = True
        for key in list(self.active):
            self.finish(key,FJT.Result.PATH_TOLERANCE_VIOLATED,'Simulation physics stopped; submit a new plan after Play')

    def step(self, dt):
        from control_msgs.action import FollowJointTrajectory as FJT
        from trajectory_msgs.msg import JointTrajectoryPoint
        try:
            if self.error:
                self.publish(status_only=True)
                return
            if not all(arm.is_physics_tensor_entity_valid() for arm in self.arms.values()):
                self.physics_stopped(None)
                self.publish(status_only=True)
                return
            self.read_state()
            if self.physics_pending:
                self.target = dict(self.actual)
                self.time = float(self.timeline.get_current_time())
                self.physics_pending = False
            self.time += dt; self.last_step = time.monotonic()
            for key, active in list(self.active.items()):
                handle, path = active['handle'], active['path']
                if handle.is_cancel_requested:
                    self.finish(key, FJT.Result.SUCCESSFUL, 'Cancelled at measured position', cancelled=True)
                    for n in path.names: self.target[n] = self.actual[n]
                    continue
                elapsed = self.time-active['start']
                q, v = path.sample(elapsed)
                self.target.update(zip(path.names, q))
                errors = [x-self.actual[n] for n, x in zip(path.names, q)]
                feedback = FJT.Feedback(joint_names=path.names)
                feedback.header.stamp = self.stamp()
                feedback.desired = JointTrajectoryPoint(positions=q, velocities=v)
                feedback.actual = JointTrajectoryPoint(positions=[self.actual[n] for n in path.names], velocities=[self.velocity[n] for n in path.names])
                feedback.error = JointTrajectoryPoint(positions=errors)
                handle.publish_feedback(feedback)
                overrides = {t.name:t.position for t in handle.request.path_tolerance}
                if any(overrides.get(n,0)>0 and abs(e)>overrides[n] for n,e in zip(path.names,errors)):
                    self.finish(key,FJT.Result.PATH_TOLERANCE_VIOLATED,'Measured path tolerance exceeded'); continue
                if elapsed >= path.duration:
                    overrides = {t.name:t.position for t in handle.request.goal_tolerance}
                    arrived = all(overrides.get(n,0)==-1 or abs(e)<= (overrides.get(n,0) or (.001 if 'gripper' in n else .015)) for n,e in zip(path.names,errors))
                    active['stable'] = active['stable']+dt if arrived else 0.
                    extra = handle.request.goal_time_tolerance.sec+handle.request.goal_time_tolerance.nanosec*1e-9
                    if active['stable'] >= .1:
                        self.finish(key,FJT.Result.SUCCESSFUL,'PhysX measured arrival')
                    elif elapsed > path.duration+(extra or 4.):
                        self.finish(key,FJT.Result.GOAL_TOLERANCE_VIOLATED,'PhysX did not reach target')
            for arm in self.arms.values():
                arm.set_dof_position_targets([[self.target[n] for n in arm.dof_names]])
            self.publish()
        except Exception as exc:
            self.error = str(exc)
            self.node.get_logger().error(self.error)
            for key in list(self.active): self.finish(key,FJT.Result.PATH_TOLERANCE_VIOLATED,self.error)

    def stamp(self):
        from builtin_interfaces.msg import Time
        n = round(self.time*1e9)
        return Time(sec=n//1000000000,nanosec=n%1000000000)

    def set_play(self, request, response):
        if request.data:self.timeline.play()
        else:self.timeline.pause()
        response.success=True;response.message='Playing' if request.data else 'Paused'
        return response

    def publish(self, status_only=False):
        from sensor_msgs.msg import JointState
        from rosgraph_msgs.msg import Clock
        from std_msgs.msg import String
        if not status_only:
            self.clock_pub.publish(Clock(clock=self.stamp()))
            names = list(self.limits)
            state = JointState(name=names,position=[self.actual[n] for n in names],velocity=[self.velocity[n] for n in names])
            state.header.stamp = self.stamp(); self.state_pub.publish(state); self.mtc_state_pub.publish(state)
            target = JointState(name=names,position=[self.target[n] for n in names]);target.header=state.header
            self.target_pub.publish(target); self.mtc_target_pub.publish(target)
        now = time.monotonic()
        if now-self.last_publish < .1: return
        self.last_publish = now
        self.publish_specimen()
        status = {'backend':'isaac_physx','simulation':True,'domain':DOMAIN,'enabled':self.timeline.is_playing() and not self.error and not self.physics_pending and now-self.last_step<1,
                  'fault':self.error,'hold_requested':False,'released_sides':[],
                  'tracking':{k:True for k in self.active},'gravity_compensation':False,'timestamp':time.time(),
                  'scene_revision':self.snapshot['revision'],'bed_revision':self.snapshot.get('bed_revision'),
                  'active':list(self.active),'sim_time':self.time,'joints':self.actual,'targets':self.target}
        self.status_pub.publish(String(data=json.dumps(status))); self.mtc_status_pub.publish(String(data=json.dumps(status)))
        tmp = STATE/'status.tmp';tmp.write_text(json.dumps(status));tmp.replace(STATE/'status.json')

    def publish_specimen(self):
        import omni.usd
        from pxr import UsdGeom
        from geometry_msgs.msg import PoseStamped
        prim=omni.usd.get_context().get_stage().GetPrimAtPath('/World/TestSpecimen')
        if not prim:return
        matrix=UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(0)
        p=matrix.ExtractTranslation();q=matrix.ExtractRotationQuat()
        msg=PoseStamped();msg.header.stamp=self.stamp();msg.header.frame_id='world'
        msg.pose.position.x,msg.pose.position.y,msg.pose.position.z=map(float,p)
        msg.pose.orientation.x,msg.pose.orientation.y,msg.pose.orientation.z=map(float,q.GetImaginary())
        msg.pose.orientation.w=float(q.GetReal());self.specimen_pub.publish(msg)

    def update(self, event):
        import rclpy
        from control_msgs.action import FollowJointTrajectory as FJT
        if self.closed:return
        for _ in range(8): self.executor.spin_once(timeout_sec=0.)
        for key,active in list(self.active.items()):
            if active['handle'].is_cancel_requested:
                for name in active['path'].names:self.target[name]=self.actual[name]
                self.finish(key,FJT.Result.SUCCESSFUL,'Cancelled at measured position',cancelled=True)
        if time.monotonic()-self.last_step>1:
            for key in list(self.active):self.finish(key,FJT.Result.PATH_TOLERANCE_VIOLATED,'Simulator stopped or paused')
            self.publish(status_only=True)

    def close(self):
        from control_msgs.action import FollowJointTrajectory as FJT
        for key in list(self.active):self.finish(key,FJT.Result.PATH_TOLERANCE_VIOLATED,'Simulator shutting down')
        self.closed=True;self.physics_sub=None;self.update_sub=None;self.stop_sub=None
        for server in self.servers:server.destroy()
        self.executor.shutdown();self.node.destroy_node();self.context.shutdown()
