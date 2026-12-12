"""Scale menu: display-only joint replay and the existing guarded physical pick."""
import json
import time
from pathlib import Path
import numpy as np
from builtin_interfaces.msg import Duration
from moveit_msgs.msg import DisplayRobotState, DisplayTrajectory, RobotTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from visualization_msgs.msg import InteractiveMarker, InteractiveMarkerControl, Marker
from interactive_markers.menu_handler import MenuHandler
from scan_motion import pose

MARKER_NAME = 'scale_virtual_replay'
REPLAY_FILE = Path(__file__).resolve().parents[1] / 'assets/replays/registered-pick-scale.json'
REPLAY_TOPIC = '/scale_replay/display_state'
SAMPLE_PERIOD = .05


def display_trajectory(stages):
    """Join saved radian joint samples for display; 50 ms per display sample."""
    if not stages or not stages[0].get('start_joints'):
        raise ValueError('Saved virtual route is empty')
    names = list(stages[0]['start_joints'])
    initial = np.asarray(list(stages[0]['start_joints'].values()), float)
    if not np.isfinite(initial).all():
        raise ValueError('Invalid initial joints')
    message = DisplayTrajectory(model_id='dual_rebot_rs')
    message.trajectory_start.joint_state.name = names
    message.trajectory_start.joint_state.position = initial.tolist()
    trajectory = RobotTrajectory()
    trajectory.joint_trajectory.joint_names = names
    count = 0
    for stage in stages:
        start = stage['start_joints']
        joints = stage['joint_names']
        samples = np.asarray(stage['positions'], float)
        if (set(start) != set(names) or not np.isfinite(list(start.values())).all()
                or not joints or len(set(joints)) != len(joints) or not set(joints) <= set(names)
                or samples.ndim != 2 or samples.shape[1] != len(joints)
                or len(samples) < 2 or not np.isfinite(samples).all()):
            raise ValueError('Invalid saved segment: ' + stage.get('stage', '?'))
        values = dict(start)
        for sample in samples:
            values.update(zip(joints, sample))
            count += 1
            ns = count * 50_000_000
            trajectory.joint_trajectory.points.append(JointTrajectoryPoint(
                positions=[float(values[name]) for name in names],
                time_from_start=Duration(sec=ns // 1_000_000_000, nanosec=ns % 1_000_000_000)))
    message.trajectory = [trajectory]
    return message


class ScaleReplayMenu:
    def init_scale_replay(self, group):
        self.scale_replay_pose = None
        self.scale_replay_track = None
        self.scale_mtc_replay = None
        self.scale_replay_pub = self.create_publisher(DisplayRobotState, REPLAY_TOPIC, 10)
        self.scale_replay_menu = MenuHandler()
        self.scale_replay_menu.insert('Replay pick to scale (VIRTUAL ONLY)', callback=self.replay_scale_route)
        replay = self.scale_replay_menu.insert('Replay scale to UTM (VIRTUAL ONLY)')
        for side in ('right', 'left'):
            self.scale_replay_menu.insert(side.title() + ' arm', parent=replay,
                callback=lambda feedback, side=side: self.replay_weigh_route(feedback, side=side))
        self.scale_replay_menu.insert(f'Pick and place on scale (REAL {self.side.upper()} ARM)',
                                      callback=self.pick_place_from_scale)
        self.create_timer(.5, self.refresh_scale_replay, callback_group=group)
        self.create_timer(SAMPLE_PERIOD, self.tick_scale_replay, callback_group=group)

    def refresh_scale_replay(self):
        status = getattr(self, 'scale_status', None)
        if not status or 'world_scale' not in status:
            return
        transform = np.asarray(status['world_scale'], float)
        if transform.shape != (4, 4) or not np.isfinite(transform).all():
            return
        if self.scale_replay_pose is not None and np.array_equal(transform, self.scale_replay_pose):
            return
        marker = InteractiveMarker()
        marker.name = MARKER_NAME
        marker.header.frame_id = 'world'
        marker.pose = pose(transform)
        marker.scale = .2
        control = InteractiveMarkerControl()
        control.always_visible = True
        control.interaction_mode = InteractiveMarkerControl.MENU
        box = Marker(type=Marker.CUBE)
        box.pose.orientation.w = 1.
        box.pose.position.z = .039
        box.scale.x, box.scale.y, box.scale.z = .274, .194, .082
        box.color.r = box.color.g = box.color.b = .75
        box.color.a = .01
        control.markers = [box]
        marker.controls = [control]
        with self.lock:
            self.server.insert(marker)
            self.scale_replay_menu.apply(self.server, MARKER_NAME)
            self.server.applyChanges()
            self.scale_replay_pose = transform.copy()

    def replay_scale_route(self, feedback):
        try:
            data = json.loads(REPLAY_FILE.read_text())
            message = display_trajectory(data['stages'])
            with self.lock:
                self.scale_mtc_replay = None
                self.scale_replay_track = (message.trajectory[0].joint_trajectory, time.monotonic())
            self.get_logger().info('Replaying saved virtual pick-to-scale route in RViz; no motor command')
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.get_logger().error('Virtual replay unavailable: ' + str(error))

    def replay_weigh_route(self, feedback, *, side=None):
        from replay_mtc_plan import PlanReplay
        side = side or self.side
        folder = Path(__file__).resolve().parents[1] / '.runtime/task-console' / f'weigh-preview-{side}-0'
        try:
            replay = PlanReplay(folder)
            with self.lock:
                self.scale_replay_track = None
                self.scale_mtc_replay = (replay, time.monotonic())
                self.scale_replay_pub.publish(replay.initial_message())
            self.get_logger().info(f'Replaying saved {side} scale/UTM plan; no motor or scale command')
        except (OSError, ValueError, KeyError, StopIteration) as error:
            self.get_logger().error('Completed scale/UTM virtual plan unavailable: ' + str(error))

    def tick_scale_replay(self):
        # Separate from MotionPlanning's paused slider and every motor command topic.
        with self.lock:
            if self.scale_mtc_replay is not None:
                replay, started = self.scale_mtc_replay
                message, _ = replay.sample(time.monotonic() - started)
                self.scale_replay_pub.publish(message)
                if time.monotonic() - started > replay.duration + 3.:
                    self.scale_mtc_replay = None
                    self.scale_replay_pub.publish(DisplayRobotState(hide=True))
                return
            if self.scale_replay_track is None:
                return
            trajectory, started = self.scale_replay_track
            index = min(int(max(0., time.monotonic() - started) / SAMPLE_PERIOD),
                        len(trajectory.points) - 1)
            message = DisplayRobotState()
            message.state.joint_state.header.frame_id = 'world'
            message.state.joint_state.name = list(trajectory.joint_names)
            message.state.joint_state.position = list(trajectory.points[index].positions)
            self.scale_replay_pub.publish(message)
            if index == len(trajectory.points) - 1:
                self.scale_replay_track = None

    def pick_place_from_scale(self, feedback):
        with self.lock:
            self.scale_replay_track = None
            self.scale_mtc_replay = None
            self.scale_replay_pub.publish(DisplayRobotState(hide=True))
        # Fresh scan and planning from measured state; never send the saved replay to motors.
        accepted, detail = self.command('pick_place')
        logger = self.get_logger()
        if accepted:logger.info(detail)
        else:logger.warning(detail)
        return accepted, detail
