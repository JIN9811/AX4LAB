"""Run the complete workcell sequence in an isolated kinematic MoveIt simulation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[1]
PLANNER = '/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/graspnet_pick_plan'


def matrix(pose):
    value = np.eye(4)
    value[:3, :3] = Rotation.from_quat(pose['orientation']).as_matrix()
    value[:3, 3] = pose['position']
    return value


def pose(matrix_value):
    return dict(position=matrix_value[:3, 3].tolist(),
                orientation=Rotation.from_matrix(matrix_value[:3, :3]).as_quat().tolist())


def target(x, y, z):
    return dict(position=[float(x), float(y), float(z)], orientation=[0., 0., 0., 1.])


class Cycle:
    def __init__(self, planner, printer):
        from virtual_lab_moveit import CLOSED_FINGER, OPEN_FINGER
        self.planner = planner
        self.joints = planner.initial_joints()
        self.open = OPEN_FINGER
        self.closed = CLOSED_FINGER
        self.printer = printer
        self.part = np.asarray(printer['specimen']['geometry']['box_world'], float)
        self.dimensions = np.asarray(printer['specimen']['geometry']['dimensions_m'], float)
        self.attached = None
        self.location = 'printer'
        self.events = []
        self.clock = 1000.
        self.gap = .15
        self.record('initial')

    def record(self, stage, **info):
        self.clock += .25
        self.events.append(dict(stage=stage, t=self.clock, tcp=self.planner.tcp(self.joints)['position'],
                                specimen=self.part[:3, 3].tolist(), location=self.location,
                                dimensions=self.dimensions.tolist(), gap_m=self.gap, **info))

    def follow(self, stage, path):
        names = list(path.joint_names)
        if not path.points or any(name not in self.joints for name in names):
            raise RuntimeError(f'Invalid virtual MoveIt trajectory for {stage}')
        if not np.allclose([self.joints[name] for name in names], path.points[0].positions, atol=.002):
            raise RuntimeError(f'Virtual trajectory start discontinuity at {stage}')
        tcp_path, part_path = [], []
        stride = max(1, len(path.points) // 26)
        for index, point in enumerate(path.points):
            self.joints.update(zip(names, point.positions, strict=True))
            tcp = self.planner.tcp(self.joints)
            if self.attached is not None:
                self.part = matrix(tcp) @ self.attached
            if index % stride == 0 or index == len(path.points) - 1:
                tcp_path.append(tcp['position'])
                part_path.append(self.part[:3, 3].tolist())
        last = path.points[-1].time_from_start
        self.clock += last.sec + last.nanosec / 1e9
        self.record(stage, waypoints=len(path.points), tcp_path=tcp_path, specimen_path=part_path)

    def grip(self, stage):
        if self.attached is not None:
            raise RuntimeError('Virtual gripper already holds a specimen')
        self.attached = np.linalg.inv(matrix(self.planner.tcp(self.joints))) @ self.part
        self.joints.update({f'right_gripper_joint{i}': self.closed for i in (1, 2)})
        self.location = 'held'
        self.record(stage)

    def release(self, stage, location, supported_part):
        if self.attached is None:
            raise RuntimeError('Virtual gripper is empty')
        if np.linalg.norm(self.part[:3, 3] - supported_part[:3, 3]) > .003:
            raise RuntimeError(f'Virtual release pose misses the {location} support')
        self.attached = None
        self.part = supported_part.copy()
        self.joints.update({f'right_gripper_joint{i}': self.open for i in (1, 2)})
        self.location = location
        self.record(stage)

    def solve(self, request, joints=None, *, specimen=None, attachment=None):
        request = dict(request, specimen_size=self.dimensions.tolist())
        return self.planner.solve(request, joints=self.joints if joints is None else joints,
                                  specimen=specimen, attached_to_tcp=pose(attachment) if attachment is not None else None,
                                  utm_gap_m=self.gap)

    def move_path(self, joints, end, *, specimen=None, attachment=None):
        goal = pose(end)
        request = (dict(phase='lift', target=goal) if attachment is not None else
                   dict(phase='observe', candidates=[dict(index=0, target=goal)]))
        _, paths = self.solve(request, joints, specimen=specimen, attachment=attachment)
        path, = paths
        return path

    def printer_pick(self):
        from virtual_lab_moveit import GRASP_OFFSET_X
        # The fixture camera mount maps the measured optical frame to the TCP.
        ideal = np.asarray(self.printer['views'][0], float)
        candidates = []
        for index, camera in enumerate(self.printer['views']):
            optical = np.asarray(camera, float)
            tcp = optical.copy()
            tcp[:3, :3] = optical[:3, :3] @ ideal[:3, :3].T
            candidates.append(dict(index=index, target=pose(tcp)))
        observed, (view,) = self.solve(dict(phase='observe', candidates=candidates))
        self.follow('printer_view', view)
        if observed['index'] != 0 or not np.allclose(matrix(self.planner.tcp(self.joints))[:3, 3],
                                                    ideal[:3, 3], atol=.002):
            raise RuntimeError('Virtual D405 reached a different view than the synthetic capture')
        self.record('printer_bed_applied', bed_down_mm=self.printer['bed']['bed_down_mm'],
                    layout_revision=self.printer['layout']['revision'], observation_frames=self.printer['bed']['valid_frames'])

        choices = []
        for index, candidate in enumerate(self.printer['specimen']['candidates']):
            grasp = np.asarray(candidate['target'], float)
            pre = np.asarray(candidate['pre'], float)
            # Match the fixture's jaw center to the model-based grasp target.
            # Its synthetic wrist has three rotational joints limited to ±1 rad.
            rotation = grasp[:3, :3]
            if abs(rotation[0, 2]) >= np.sin(.98):
                continue
            if np.max(np.abs(Rotation.from_matrix(rotation).as_euler('XYZ'))) >= .98:
                continue
            grasp[:3, 3] -= grasp[:3, 0] * GRASP_OFFSET_X
            pre[:3, 3] -= pre[:3, 0] * GRASP_OFFSET_X
            choices.append(dict(index=index, pregrasp=pose(pre), grasp=pose(grasp)))
        if not choices:
            raise RuntimeError('Registered STL has no candidate within the virtual wrist limits')
        selected, paths = self.solve(dict(phase='approach', preview=True, candidates=choices),
                                     specimen=pose(self.part))
        pre, approach, lift = paths
        self.follow('printer_pregrasp', pre)
        self.follow('printer_approach', approach)
        self.grip('printer_picked')
        self.follow('printer_lift', lift)
        self.events[-1]['candidate'] = selected['index']

    def weigh(self, pan):
        from scale_weigh import WeightReading, plan_scale_pan, plan_scale_paths, weigh_and_regrasp
        import time

        targets = plan_scale_pan(self.attached, self.part, self.dimensions, pan)
        cycle = self

        class Robot:
            def prepare(self):
                predicted = cycle.joints.copy()
                settled = targets['object_settled']
                original = cycle.attached.copy()
                # The native attached-box planner treats touching primitives
                # as collision. Model seating with a 0.5 mm proxy clearance.
                collision_box = settled.copy()
                collision_box[2, 3] += .0005
                grasped = np.linalg.inv(targets['regrasp']) @ collision_box

                def plan_arm(stage, start, end):
                    if not np.allclose(matrix(cycle.planner.tcp(predicted))[:3, 3], start[:3, 3], atol=.002):
                        raise RuntimeError('Scale preplanning lost TCP continuity')
                    holding = stage.endswith('loaded')
                    path = cycle.move_path(predicted, end, specimen=None if holding else pose(settled),
                                           attachment=(grasped if stage == 'lift_loaded' else original) if holding else None)
                    predicted.update(zip(path.joint_names, path.points[-1].positions, strict=True))
                    return path

                def check_gripper(stage, tcp):
                    finger = cycle.open if stage == 'release' else cycle.closed
                    predicted.update({f'right_gripper_joint{i}': finger for i in (1, 2)})
                    return bool(cycle.dimensions[1] < .075 and np.isfinite(tcp).all())

                paths = plan_scale_paths(targets, matrix(cycle.planner.tcp(cycle.joints)), plan_arm=plan_arm,
                                         check_gripper=check_gripper)
                cycle.record('scale_route_planned', planned_paths=list(paths))
                return paths

            def place_and_retreat(self, paths):
                cycle.follow('scale_carry', paths['carry_loaded'])
                cycle.follow('scale_descend', paths['descend_loaded'])
                cycle.release('scale_release', 'scale', targets['object_settled'])
                cycle.follow('scale_gripper_clear', paths['retreat_open'])

            def verify_supported_and_clear(self, _paths):
                return bool(cycle.location == 'scale' and cycle.attached is None and
                            np.allclose(matrix(cycle.planner.tcp(cycle.joints)), targets['pre'], atol=.002))

            def regrasp_and_lift(self, paths):
                cycle.follow('scale_reapproach', paths['approach_open'])
                cycle.grip('scale_regrasp')
                cycle.follow('scale_lift', paths['lift_loaded'])

            def verify_holding(self, _paths):
                return cycle.location == 'held' and cycle.attached is not None

        robot = Robot()

        class Scale:
            next = 0

            def verify_ready(self):
                cycle.record('scale_ready')

            def read(self, timeout_s):
                if not robot.verify_supported_and_clear(None):
                    raise RuntimeError('Virtual weighing requires supported part and clear gripper')
                grams = (12.2, 12.25, 12.3)[self.next]
                self.next += 1
                cycle.record('scale_sample', grams=grams)
                if self.next == 3:
                    cycle.record('scale_weight', weight_g=12.25)
                return WeightReading(grams, time.time(), self.next)

        return weigh_and_regrasp(robot, Scale())

    def stage_utm(self, support):
        from rebot_vr_mock.point_place import placement_targets
        place = placement_targets(self.attached, self.part, self.dimensions,
                                  [support.x, support.y, support.z], 0., support=support)
        predicted = self.joints.copy()
        paths = []
        for goal, held in ((place['pre'], True), (place['final'], True), (place['pre'], False)):
            if not held:
                predicted.update({f'right_gripper_joint{i}': self.open for i in (1, 2)})
            path = self.move_path(predicted, goal, attachment=self.attached if held else None,
                                  specimen=None if held else pose(place['object_settled']))
            predicted.update(zip(path.joint_names, path.points[-1].positions, strict=True))
            paths.append(path)
        self.follow('utm_carry', paths[0])
        self.follow('utm_descend', paths[1])
        self.release('utm_release', 'utm', place['object_settled'])
        self.follow('utm_gripper_clear', paths[2])
        # Move clear of the full upper platen sweep before compression.
        clear = matrix(target(support.x - .18, support.y, .11))
        outside = self.move_path(self.joints, clear, specimen=pose(self.part))
        self.follow('utm_arm_outside', outside)

    def experiment(self, support, specimen_id):
        if self.location != 'utm' or self.attached is not None:
            raise RuntimeError('UTM cycle requires the specimen on the platen')
        tcp = np.asarray(self.planner.tcp(self.joints)['position'])
        if np.linalg.norm(tcp[:2] - [support.x, support.y]) <= support.size / 2 + .03:
            raise RuntimeError('Virtual gripper is still near the UTM crosshead sweep')
        start = self.clock
        self.gap = float(self.dimensions[2])
        self.record('utm_test_start', experiment_id='virtual-compression-1')
        self.clock += 3.
        self.dimensions = self.dimensions.copy()
        self.dimensions[2] *= .8
        self.part[2, 3] = support.z + self.dimensions[2] / 2.
        self.gap = float(self.dimensions[2])
        self.record('utm_test_complete')
        record = dict(experiment_id='virtual-compression-1', specimen_id=specimen_id, status='completed',
                      started_at=start, completed_at=self.clock)
        self.gap = .15
        self.record('utm_open')
        observation = dict(experiment_id=record['experiment_id'], specimen_id=specimen_id, surface='utm_platen',
                           captured_at=self.clock, layout_revision=self.printer['layout']['revision'])
        self.record('utm_posttest_observation')
        return record, observation

    def recover(self, support, table, test, observation):
        from types import SimpleNamespace
        from utm_recovery import plan_recovery
        from virtual_lab_moveit import GRASP_OFFSET_X

        z = float(self.part[2, 3])
        x, y = support.x - GRASP_OFFSET_X, support.y
        datum = dict(mode='serial', serial_connected=True, serial_calibrated=True, applied=True,
                     layout_revision=observation['layout_revision'], gap_mm=self.gap * 1000.,
                     contacts=dict(lower=[support.x, y, support.z], upper=[support.x, y, support.z + self.gap]))
        samples = [dict(timestamp=self.clock + delta, utm=datum) for delta in (.2, .7)]
        candidate = dict(index=0, pregrasp=target(x-.055, y, z), grasp=target(x, y, z),
                         closed_finger=self.closed, carry=target(table.x - GRASP_OFFSET_X, y, z+.06),
                         place=target(table.x - GRASP_OFFSET_X, y, z+.001),
                         retreat=target(table.x-GRASP_OFFSET_X-.04, y, .055))

        def planner(_node, phase, *, measured_start, preview_object, candidates, scene_override, supports,
                    source_support, destination_support):
            report, paths = self.solve(dict(phase=phase, preview=True, candidates=candidates,
                                            source_support=source_support, destination_support=destination_support),
                                       measured_start, specimen=pose(preview_object))
            return report['index'], paths, report

        holder = SimpleNamespace(region=support, surface_revision=observation['layout_revision'])
        context, _, paths, _ = plan_recovery(holder, test, observation, samples, required_clearance_m=.09,
            preview_object=self.part.copy(), scene=None, joints=self.joints, destination=table,
            candidates=[candidate], now=self.clock+1., planner=planner)
        self.clock += 1.
        self.record('utm_retrieval_verified', gap_m_verified=context['gap_m'])
        self.follow('return_pregrasp', paths[0])
        self.follow('return_approach', paths[1])
        self.grip('utm_recovered')
        self.follow('return_lift', paths[2])
        self.follow('return_carry', paths[3])
        self.follow('table_descend', paths[4])
        settled = self.part.copy()
        settled[2, 3] = table.z + self.dimensions[2] / 2.
        self.release('table_release', 'table', settled)
        self.follow('table_retreat', paths[5])


def run(output):
    from rebot_vr_mock.grasp_search import Region
    from virtual_lab_moveit import CENTER_Y, STATION_X, SURFACE_Z, VirtualMoveIt

    printer = json.loads((output / 'printer.json').read_text())
    planner = VirtualMoveIt(PLANNER, output / 'native')
    cycle = Cycle(planner, printer)
    table = Region(x=STATION_X['table'], y=CENTER_Y, z=SURFACE_Z, size=.13, yaw=0., surface='table')
    scale = Region(x=STATION_X['scale'], y=CENTER_Y, z=SURFACE_Z, size=.13, yaw=0., surface='scale_pan', circle=True)
    press = Region(x=STATION_X['utm'], y=CENTER_Y, z=SURFACE_Z, size=.148, yaw=0., surface='utm_platen',
                   circle=True, ceiling=cycle.gap)
    try:
        cycle.printer_pick()
        weight = cycle.weigh(scale)
        cycle.stage_utm(press)
        test, observation = cycle.experiment(press, printer['specimen']['stl_id'])
        cycle.recover(press, table, test, observation)
    finally:
        (output / 'trace.json').write_text(json.dumps(cycle.events, indent=2, allow_nan=False) + '\n')
    result = dict(status='completed', mode='isolated_virtual', fixture='synthetic Cartesian MoveIt robot and supports',
                  specimen_id=test['specimen_id'], weight_g=weight.weight_g, final_location=cycle.location,
                  simulation_time_s=cycle.clock - cycle.events[0]['t'], experiment=test,
                  stations=dict(x_m=STATION_X, y_m=CENTER_Y, surface_z_m=SURFACE_Z), events=cycle.events)
    (output / 'result.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps({key: result[key] for key in ('status', 'weight_g', 'final_location', 'simulation_time_s')}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--image', default='rebot-tasks:mtc-vision')
    parser.add_argument('--isolated-worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    output = args.output.resolve()
    if args.isolated_worker:
        if os.environ.get('ROS_DOMAIN_ID') != '179':
            raise RuntimeError('Isolated virtual domain 179 is required')
        run(output)
        return
    output.mkdir(parents=True, exist_ok=False)
    subprocess.run([sys.executable, str(ROOT/'tools/virtual_lab_printer.py'), '--output', str(output)],
                   stdout=subprocess.DEVNULL, check=True)
    subprocess.run(['docker', 'run', '--rm', '--network', 'none', '--ipc', 'private', '--cap-drop', 'ALL',
                    '--user', f'{os.getuid()}:{os.getgid()}', '-e', 'HOME=/tmp', '-e', 'ROS_DOMAIN_ID=179',
                    '-v', f'{ROOT}:/workspace:ro', '-v', f'{output}:/result', '--entrypoint', 'bash', args.image,
                    '-lc', 'source /opt/ros/jazzy/setup.bash && source /opt/rebot-bt/install/setup.bash && '
                    'export PYTHONPATH=/workspace/tools:/workspace/src/rebot_vr_mock:/workspace/console:'
                    '/workspace/src/rebot_bt_console/test:$PYTHONPATH && '
                    'exec python3 /workspace/tools/virtual_lab_cycle.py --output /result --isolated-worker'],
                   check=True)


if __name__ == '__main__':
    main()
