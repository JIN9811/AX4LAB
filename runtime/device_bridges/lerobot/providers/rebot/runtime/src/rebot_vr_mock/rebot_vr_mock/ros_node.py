"""Sole mock controller publisher. No CAN, serial, SDK or physical backend."""
import json
import time
import xml.etree.ElementTree as E
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from geometry_msgs.msg import PoseStamped
from sensor_msgs.msg import JointState
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from std_msgs.msg import String
from std_srvs.srv import Trigger
from rcl_interfaces.msg import SetParametersResult
from tf2_ros import Buffer, TransformListener, TransformException
from .control import Pose, Clutch, Supervisor, InputGuard, JointMap, source_monotonic_time, command_current
from .mapping import parse_packet, controller_in_base
from .side_identity import SIDE_SCHEMA
from .gripper_width import open_position, standalone_gripper
from .gripper_coordinates import motor_to_finger

SIDES = ('left', 'right')


class MockSupervisor(Node):
    def set_translation_scale(self, parameters):
        values = [p.value for p in parameters if p.name == 'translation_scale']
        if not values:
            return SetParametersResult(successful=True)
        value = values[-1]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or not 0.5 <= value <= 5.0:
            return SetParametersResult(successful=False, reason='translation_scale must be between 0.5 and 5.0')
        if any(c.origin is not None for c in self.clutches.values()):
            return SetParametersResult(successful=False, reason='Release both grips before changing translation_scale')
        for clutch in self.clutches.values():
            clutch.scale = float(value)
        return SetParametersResult(successful=True)

    def __init__(self):
        super().__init__('vr_supervisor')
        duration = self.declare_parameter('command_duration_s', .02).value
        if not np.isfinite(duration) or not 0 < duration <= .1:
            raise ValueError('command_duration_s must be positive and no greater than feedback max age')
        self.trajectory_time_ns = round(duration * 1e9)
        self.declare_parameter('robot_description', '')
        model = E.fromstring(self.get_parameter('robot_description').value)
        plugins = model.findall('ros2_control/hardware/plugin')
        if len(plugins) != 2 or any(p.text != 'mock_components/GenericSystem' for p in plugins):
            raise ValueError('mock-only supervisor rejects physical robot description')
        self.supervisor = Supervisor()
        scale = self.declare_parameter('translation_scale', 1.0).value
        self.clutches = {s: Clutch(scale=scale, rotation_frame='world') for s in SIDES}
        self.add_on_set_parameters_callback(self.set_translation_scale)
        self.input_guards = {s: InputGuard() for s in SIDES}
        self.maps = {}
        self.gripper_maps = {}
        self.gripper_ranges = {}
        self.gripper_max_velocity = {}
        standalone = self.declare_parameter('standalone_mock', False).value
        for side in SIDES:
            names = tuple(f'{side}_joint{i}' for i in range(1,7))
            bounds = [model.find(f"joint[@name='{n}']/limit") for n in names]
            self.maps[side] = JointMap(names, [(float(b.get('lower')), float(b.get('upper'))) for b in bounds])
            fingers = tuple(f'{side}_gripper_joint{i}' for i in (1, 2))
            bounds = [model.find(f"joint[@name='{n}']/limit") for n in fingers]
            limits = [(float(b.get('lower')), float(b.get('upper'))) for b in bounds]
            self.gripper_maps[side] = JointMap(fingers, limits)
            # Official demo sends the same position to both independent joints.
            # Feedback may use the full rail. Trigger targets retain the physical
            # 270-degree command limit in the same coordinates as measured state.
            if standalone:
                mapping, opened, _ = standalone_gripper(side)
                command_open = mapping.motor_to_finger(opened)
            else:
                command_open = motor_to_finger(side,open_position(side))
            self.gripper_ranges[side] = (max(lo for lo, hi in limits), min(command_open, *(hi for lo, hi in limits)))
            for name in fingers:
                velocity = self.declare_parameter(
                    f'robot_description_planning.joint_limits.{name}.max_velocity',
                    rclpy.Parameter.Type.DOUBLE).value
                if not np.isfinite(velocity) or velocity <= 0:
                    raise ValueError('gripper max_velocity must be finite and positive')
                self.gripper_max_velocity[name] = velocity
        self.positions, self.targets, self.raw, self.triggers = {}, {}, {}, {}
        self.engaged_at = {s: float('inf') for s in SIDES}
        self.ik_codes = {s: 'idle' for s in SIDES}
        self.last_rejection = ''
        self.measured_state = None
        self.sync_generation = 0
        self.sync_state = 'idle'
        self.sync_targets, self.sync_adjusted = {}, {}
        self.sync_started = 0.
        self.sync_error = ''
        self.buffer = Buffer()
        self.listener = TransformListener(self.buffer, self)
        self.cmd = {s: self.create_publisher(JointTrajectory, f'/{s}_arm_controller/joint_trajectory', 1) for s in SIDES}
        self.grip = {s: self.create_publisher(JointTrajectory, f'/{s}_gripper_controller/joint_trajectory', 1) for s in SIDES}
        self.poses = {s: self.create_publisher(PoseStamped, f'/{s}/target_pose', 1) for s in SIDES}
        self.accepted = self.create_publisher(JointState, '/vr/accepted_targets', 1)
        self.status = self.create_publisher(String, '/vr/status', 1)
        self.create_subscription(JointState, '/joint_states', self.on_state, qos_profile_sensor_data)
        self.create_subscription(JointState, '/hardware/joint_states', self.on_measured_state, qos_profile_sensor_data)
        # One topic carries both hands: depth=1 can overwrite the left packet
        # with the right packet from the same XR frame. Source-age checks still
        # reject backlog, independently of this transport buffer.
        self.create_subscription(String, '/vr/input', self.on_input, 10)
        for side in SIDES:
            self.create_subscription(JointState, f'/{side}/ik_targets', lambda m,s=side: self.on_ik_target(s,m), 1)
        self.create_service(Trigger, '/vr/arm', lambda req,res: self.mode('TELEOP',res))
        self.create_service(Trigger, '/vr/reset', lambda req,res: self.mode('HOLD',res))
        self.create_service(Trigger, '/vr/synchronize', self.synchronize)
        self.create_service(Trigger, '/vr/complete_sync', self.complete_sync)
        self.create_timer(0.01, self.tick)
        self.create_timer(0.1, self.publish_status)
        self.get_logger().info('MOCK ONLY: no physical backend; explicit /vr/arm required')

    def mode(self, desired, response):
        if desired == 'TELEOP' and self.sync_state in ('pending', 'ready', 'failed'):
            response.success = False
            response.message = 'measured-pose synchronization required: '+self.sync_error
            return response
        if desired == 'HOLD' and self.sync_state in ('pending', 'ready'):
            self.sync_state, self.sync_error = 'failed', 'synchronization cancelled'
        response.success = self.supervisor.request_mode(desired, time.monotonic())
        response.message = self.supervisor.reason if response.success else 'fresh feedback, released grips and reset required'
        if response.success:
            for c in self.clutches.values():
                c.release()
            self.raw.clear()
        return response

    def on_measured_state(self, msg):
        """Read-only feedback; this node still publishes only virtual trajectories."""
        try:
            stamp = msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9
            source = source_monotonic_time(stamp, self.get_clock().now().nanoseconds / 1e9,
                                           time.monotonic(), .1)
            names = tuple(n for side in SIDES for m in (self.maps[side], self.gripper_maps[side]) for n in m.names)
            if len(msg.name) != len(msg.position) or len(set(msg.name)) != len(msg.name):
                raise ValueError('invalid measured joint names')
            values = dict(zip(msg.name, msg.position))
            if not all(n in values and np.isfinite(values[n]) for n in names):
                raise ValueError('complete finite measured joints required')
            self.measured_state = (source, values)
        except ValueError:
            self.measured_state = None

    def measured_sync_target(self, now):
        if self.measured_state is None or not 0 <= now-self.measured_state[0] <= .1:
            raise ValueError('measured joints missing/stale')
        measured = self.measured_state[1]
        targets, adjusted = {}, {}
        for side in SIDES:
            for mapping, tolerance in ((self.maps[side], None), (self.gripper_maps[side], 1e-6)):
                for name, (lo, hi) in zip(mapping.names, mapping.limits):
                    value = float(np.clip(measured[name], lo, hi))
                    delta = value-measured[name]
                    if tolerance is not None and abs(delta) > tolerance:
                        raise ValueError(f'{name}: measured pose exceeds model limit')
                    targets[name] = value
                    if delta:adjusted[name] = delta
        return targets, adjusted

    def synchronize(self, request, response):
        """Reseed the live JTCs while the broker has physical output blocked."""
        self.sync_generation += 1
        self.sync_state, self.sync_error = 'pending', ''
        self.sync_started = time.monotonic()
        self.supervisor.mode, self.supervisor.reason = 'HOLD', 'synchronizing measured pose'
        self.supervisor.blocked = {s: True for s in SIDES}
        for clutch in self.clutches.values():clutch.release()
        self.targets.clear();self.raw.clear();self.triggers.clear()
        self.engaged_at = {s: float('inf') for s in SIDES}
        try:
            self.sync_targets, self.sync_adjusted = self.measured_sync_target(self.sync_started)
            response.success = True
            response.message = json.dumps({'generation':self.sync_generation})
        except ValueError as exc:
            self.sync_state, self.sync_error = 'failed', str(exc)
            response.success, response.message = False, str(exc)
        self.publish_status()
        return response

    def sync_tick(self, now):
        if self.sync_state != 'pending':return False
        try:
            current, _ = self.measured_sync_target(now)
            if now-self.sync_started > 2.:raise ValueError('virtual controller synchronization timed out')
            if any(abs(current[n]-v) > (1e-3 if 'gripper' in n else .01) for n,v in self.sync_targets.items()):
                raise ValueError('measured pose moved during synchronization; reconnect from current pose')
            for side in SIDES:
                for mapping, publisher in ((self.maps[side],self.cmd[side]), (self.gripper_maps[side],self.grip[side])):
                    self.publish_target(side,mapping.names,[self.sync_targets[n] for n in mapping.names],publisher)
            fresh = all(self.sync_started <= t <= now and now-t <= .1 for t in self.supervisor.states.values())
            matched = all(n in self.positions and abs(self.positions[n]-v) <= (1e-5 if 'gripper' in n else 1e-4)
                          for n,v in self.sync_targets.items())
            if fresh and matched:
                self.sync_state = 'ready'
                self.supervisor.mode = 'HOLD'
                self.supervisor.reason = 'synchronized to measured pose; release grips and arm'
                self.publish_status()
        except ValueError as exc:
            self.sync_state, self.sync_error = 'failed', str(exc)
            self.publish_status()
        return True

    def complete_sync(self, request, response):
        """The common Robot.connect transaction has finished its HOLD setup."""
        try:
            if self.sync_state != 'ready':raise ValueError('synchronization is not ready')
            self.measured_sync_target(time.monotonic())  # Still require fresh valid feedback.
            if not self.supervisor.fresh(time.monotonic()):raise ValueError('virtual feedback stale')
            if any(n not in self.positions or abs(self.positions[n]-v) > (1e-5 if 'gripper' in n else 1e-4)
                   for n,v in self.sync_targets.items()):
                raise ValueError('virtual pose changed before activation; reconnect')
            self.sync_state = 'active'
            response.success = True
            response.message = json.dumps({'generation':self.sync_generation})
        except ValueError as exc:
            self.sync_state, self.sync_error = 'failed', str(exc)
            response.success, response.message = False, str(exc)
        self.publish_status()
        return response

    def on_state(self, msg):
        age = self.get_clock().now().nanoseconds / 1e9 - (msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9)
        if len(msg.name) != len(msg.position) or len(set(msg.name)) != len(msg.name) or not 0 <= age <= 0.1:
            return
        values = dict(zip(msg.name, msg.position))
        now = time.monotonic()
        for side in SIDES:
            names = self.maps[side].names
            fingers = self.gripper_maps[side].names
            if not all(n in values for n in (*names, *fingers)):
                continue
            try:
                self.maps[side].validate(names, [values[n] for n in names])
                self.gripper_maps[side].validate(fingers, [values[n] for n in fingers])
            except ValueError:
                self.supervisor.trip('invalid feedback')
                return
            self.positions.update({n: values[n] for n in (*names, *fingers)})
            self.supervisor.feedback(side, now-age)

    def tcp(self, side):
        transform = self.buffer.lookup_transform(f'{side}_base_link', f'{side}_tcp', Time())
        stamp = transform.header.stamp.sec+transform.header.stamp.nanosec/1e9
        try:
            source_monotonic_time(stamp,self.get_clock().now().nanoseconds/1e9,time.monotonic(),0.1)
        except ValueError as exc:
            self.supervisor.trip('stale TCP transform')
            raise ValueError('stale TCP transform') from exc
        t = transform.transform
        return Pose((t.translation.x,t.translation.y,t.translation.z), (t.rotation.x,t.rotation.y,t.rotation.z,t.rotation.w))

    def on_input(self, msg):
        try:
            p = parse_packet(json.loads(msg.data))
            side = p['side']
            if not self.input_guards[side].accept(p['seq'], p['timestamp'], time.time(), p['valid']):
                self.supervisor.input(side, time.monotonic(), grip=False, valid=False)
                self.clutches[side].release()
                self.last_rejection = 'stale/replayed/invalid input; release and re-clutch'
                return
            now = time.monotonic()
            # Preserve source age; receipt of an old packet cannot extend its lease.
            source_mono = now - max(0, time.time()-p['timestamp'])
            self.supervisor.input(side, source_mono, grip=p['grip'], valid=True)
            if self.supervisor.allowed(side, now):
                pose = p['pose']
                if p['frame'] == 'world':
                    # Both translation and rotation use the same table/world axes;
                    # only the representation changes for each mounted base.
                    t = self.buffer.lookup_transform(f'{side}_base_link', 'world', Time()).transform
                    base_from_world = Pose((t.translation.x,t.translation.y,t.translation.z),
                                           (t.rotation.x,t.rotation.y,t.rotation.z,t.rotation.w))
                    pose = controller_in_base(pose, base_from_world)
                if self.clutches[side].origin is None:
                    self.clutches[side].engage(pose, self.tcp(side))
                    self.engaged_at[side] = now
                    self.raw.pop(side, None)
                self.targets[side] = self.clutches[side].update(pose)
                self.triggers[side] = p['trigger']
            else:
                self.clutches[side].release()
                self.targets.pop(side, None)
        except (ValueError, TypeError, json.JSONDecodeError, TransformException) as exc:
            self.last_rejection = str(exc)
            for side in SIDES:
                self.supervisor.input(side, time.monotonic(), grip=False, valid=False)
                self.clutches[side].release()

    def on_ik_target(self, side, msg):
        try:
            if not msg.position:
                raise ValueError('IK has no feasible step')
            values = self.maps[side].validate(msg.name, msg.position)
            stamp = msg.header.stamp.sec + msg.header.stamp.nanosec/1e9
            source = source_monotonic_time(stamp, self.get_clock().now().nanoseconds/1e9,
                                           time.monotonic(), 0.1)
            self.raw[side] = (source, values)
            self.ik_codes[side] = 'tracking'
        except ValueError as exc:
            self.raw.pop(side, None)
            self.ik_codes[side] = 'no_target'
            self.last_rejection = f'{side}: {exc}'

    def current_ik_target(self, side, now):
        if not self.supervisor.allowed(side, now) or side not in self.raw:
            return None
        source, values = self.raw[side]
        if not command_current(source, self.engaged_at[side], now):
            return None
        return values

    def publish_target(self, side, names, values, publisher):
        msg = JointTrajectory()
        msg.joint_names = list(names)
        # Start immediately; the JTC interpolates over a short bounded horizon.
        msg.points = [JointTrajectoryPoint(positions=[float(v) for v in values],
                      time_from_start=Duration(sec=0,nanosec=self.trajectory_time_ns))]
        publisher.publish(msg)
        logged = JointState()
        logged.header.stamp = self.get_clock().now().to_msg()
        logged.name, logged.position = list(names), list(map(float,values))
        self.accepted.publish(logged)

    def tick(self):
        now = time.monotonic()
        if self.sync_tick(now):return
        for side in SIDES:
            enabled = self.supervisor.allowed(side, now)
            if not enabled:
                self.clutches[side].release()
                self.targets.pop(side, None)
            if enabled and side in self.targets:
                target = self.targets[side]
                msg = PoseStamped()
                msg.header.stamp = self.get_clock().now().to_msg()
                msg.header.frame_id = side+'_base_link'
                msg.pose.position.x, msg.pose.position.y, msg.pose.position.z = map(float,target.position)
                msg.pose.orientation.x, msg.pose.orientation.y, msg.pose.orientation.z, msg.pose.orientation.w = map(float,target.quaternion)
                self.poses[side].publish(msg)
            else:
                self.ik_codes[side] = 'idle'
            names = self.maps[side].names
            if not all(n in self.positions for n in names):
                continue
            measured = np.array([self.positions[n] for n in names])
            target = self.current_ik_target(side, now) if enabled else None
            self.publish_target(side, names, measured if target is None else target, self.cmd[side])
            fingers = self.gripper_maps[side].names
            if all(n in self.positions for n in fingers):
                lower, upper = self.gripper_ranges[side]
                desired = lower+(upper-lower)*(1-self.triggers.get(side,0.5))
                goals = []
                for name in fingers:
                    current = self.positions[name]
                    goal = desired if enabled else current
                    step = self.gripper_max_velocity[name] * self.trajectory_time_ns / 1e9
                    goals.append(current+float(np.clip(goal-current,-step,step)))
                self.publish_target(side, fingers, goals, self.grip[side])

    def publish_status(self):
        now = time.monotonic()
        allowed = {s:self.supervisor.allowed(s,now) for s in SIDES}
        self.status.publish(String(data=json.dumps(dict(backend='mock', side_schema=SIDE_SCHEMA, mode=self.supervisor.mode,
            reason=self.supervisor.reason, allowed=allowed, ik=self.ik_codes,
            input_sequence={s:g.sequence for s,g in self.input_guards.items()},
            grips=self.supervisor.grips, blocked=self.supervisor.blocked,
            pose_sync=dict(generation=self.sync_generation,state=self.sync_state,
                           error=self.sync_error,adjusted=self.sync_adjusted),
            rejection=self.last_rejection,
            feedback_age_ms={s:round((now-t)*1000,2) if np.isfinite(t) else None for s,t in self.supervisor.states.items()}))))


def main():
    rclpy.init()
    node = MockSupervisor()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
