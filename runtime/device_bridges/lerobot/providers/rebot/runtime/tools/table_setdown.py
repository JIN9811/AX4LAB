"""Local Cartesian update between two fixed ends of a solved MTC transfer."""
import copy
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from grasp_place import matrix
from placement_feedback import measured_tcp, placement_height
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.gripper_assets import replace_payload
from rebot_vr_mock.gripper_coordinates import model_finger_position
from rebot_vr_mock.planning_execution import validate_start
from scan_motion import pose
from table_regrasp import measured_table_setdown, settled_on_pan


# Effective pan-to-table travel at the two B601 handoff stations, in metres.
# Paired D405 table planes and specimen tops at opening/settlement, 2026-12-29/30.
# Longitudinal and transverse wrist attitudes have different FK residuals.
# Values exclude the separately applied 2 mm table release trim.
_PAN_TO_TABLE_M = {'left': (.2815, .280), 'right': (.288, .2765)}


def table_travel_bias(placement, side, final):
    """Return the measured differential for these stations, not a world Z edit."""
    if side not in _PAN_TO_TABLE_M or 'point' not in placement['scale']:
        return 0.
    pan = np.asarray(placement['scale']['point'])
    table = np.asarray(placement['table_point'])
    station = [.345, .085 if side == 'left' else -.085, 0.]
    if (not np.allclose(table, station, atol=.001, rtol=0)
            or not .270 <= pan[2] <= .281
            or np.linalg.norm(pan[:2]-[.696,-.038]) > .065):
        return 0.
    # Use the selected wrist approach, not the requested compression axis.
    direction = final[:2,0]
    along, across = _PAN_TO_TABLE_M[side]
    if direction[0] > .90:
        travel = along
    elif direction[1] * (1 if side == 'right' else -1) > .90:
        travel = across
    else:
        return 0.
    return min(0., float(pan[2] - travel))


def center_table_release(placement, side, relative, final):
    """Compensate the measured along-jaw seating error without changing Z.

    In the paired right D405 recordings, the box center was 16.9 mm
    farther back at regrasp after longitudinal vs transverse setdown.
    Correct only this component, in the horizontal table frame. The
    preplanned regrasp, support height and transverse setdown stay fixed.
    """
    if side != 'right' or placement.get('print_axis') != 'y' or 'table_relative' not in placement:
        return relative, final
    table = placement['table']
    grasp = table['object_settled'] @ np.linalg.inv(placement['table_relative'])
    # The second grasp closes along TCP Y. Its perpendicular is the
    # direction in which the fingers can pass in front of the object.
    longitudinal = np.array([grasp[1,1], -grasp[0,1]])
    direction = final[:2,0]
    if np.linalg.norm(direction) < .5:
        return relative, final
    projection = float(longitudinal @ direction / np.linalg.norm(direction))
    # Identify the longitudinal wrist by its travel direction. An oblique
    # face changes the projection (e.g. 0.83 at 34 degrees), not the wrist
    # calibration. Keep the component along the new grasp continuously.
    if abs(projection) < .9 and abs(direction[0]) < .9 * np.linalg.norm(direction):
        return relative, final
    corrected = final.copy()
    corrected[:2,3] += .016 * projection * longitudinal
    return np.linalg.solve(corrected, table['object_final']), corrected


class TableSetdown:
    """Per-run feedback for the scale-to-table leg. Never re-run the candidate search."""

    def __init__(self, node, placement, route, scaling):
        self.node, self.placement, self.route, self.scaling = node, placement, route, scaling
        self.pool = self.future = self.final = None

    def on_pan(self, release_tcp, released):
        settled = settled_on_pan(self.placement, release_tcp)
        scale = self.placement['scale']
        # Keep the scene's existing numerical separation from the support.
        scene = copy.copy(released)
        scene.world = copy.copy(released.world)
        objects = list(scene.world.collision_objects)
        i = next(i for i, obj in enumerate(objects) if obj.id == 'grasp_search_specimen')
        obj = objects[i] = copy.deepcopy(objects[i])
        box = settled.copy()
        box[2, 3] = obj.primitive_poses[0].position.z
        obj.primitive_poses[0] = pose(box)
        scene.world.collision_objects = objects
        scale['object_settled'] = settled
        return scene

    def measure(self, owner, joints):
        # The grip contact and finger-model sync have completed. Read the
        # measured arm here, not the command retained before jaw closure.
        try:
            closed = measured_tcp(self.node, joints)
        except ValueError as error:
            self.node.log('MTC_TABLE_FEEDBACK_UNAVAILABLE', side=self.node.side, reason=str(error))
            return
        relative, final = measured_table_setdown(self.placement, closed)
        relative, self.final = center_table_release(self.placement, self.node.side, relative, final)
        bias = table_travel_bias(self.placement, self.node.side, self.final)
        if bias:
            self.final = self.final.copy()
            self.final[2,3] += bias
            relative = np.linalg.solve(self.final, self.placement['table']['object_final'])
        self.joints = joints.copy()
        self.placement['regrasp_relative'] = relative
        self.node.log('MTC_TABLE_GRASP_MEASURED', side=self.node.side,
                      wrist_travel_bias_mm=bias * 1000.,
                      feedback_timestamp=owner.get('timestamp'), scale_close_tcp=closed.tolist(),
                      scale_settled_pose=self.placement['scale']['object_settled'].tolist(),
                      tcp_specimen=relative.tolist(), table_release_tcp=self.final.tolist())

    def bind(self, attachment):
        if self.final is not None:
            obj = attachment.object
            obj.pose = pose(self.placement['regrasp_relative'] @ np.linalg.inv(matrix(obj.primitive_poses[0])))

    def prepare(self, released, attachment):
        if self.final is None:
            return
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='table-setdown')
        self.future = self.pool.submit(self._centered_paths, released, attachment)

    def _centered_paths(self, released, attachment):
        """Keep measured XY when only the last part of the descent is blocked."""
        nominal = self.placement['table']['final']
        started = time.monotonic()
        # The gripper and the carried box keep their measured transform.
        # Evaluate complete approach/retreat pairs, never a partial path.
        room = max(0., float(nominal[2, 3] - self.final[2, 3]))
        for rise in dict.fromkeys(min(room, r) for r in (0., .002, .004, .006, .008, .012, room)):
            target = self.final.copy()
            target[2, 3] += rise
            try:
                pair = setdown_paths(self.node, self.route, released, attachment,
                                     self.joints, target, self.scaling)
            except RuntimeError as error:
                if (not str(error).startswith('Cartesian approach/lift incomplete or colliding')
                        or rise >= room or self.node.stop_event.is_set()):
                    raise
                continue
            return (*pair[:2], time.monotonic() - started if rise else pair[2], target)

    def apply(self, job):
        # Commit the pair once, before descent. Late results cannot replace
        # the withdrawal after the original descent has already started.
        future, self.future = self.future, None
        if future is None:
            return
        table = self.placement['table']
        try:
            down, up, seconds, self.final = future.result(timeout=0)
        except (OSError, RuntimeError, ValueError) as error:
            # Keep the original MTC pair. The FK gap is diagnostic only.
            gap = placement_height(table['final'], table['final'], self.placement['regrasp_relative'],
                                   self.placement['dimensions'], self.placement['table_point'][2])
            self.node.log('MTC_TABLE_FEEDBACK_FALLBACK', side=self.node.side,
                          reason=str(error) or 'Cartesian update pending at carry endpoint',
                          bottom_gap_mm=gap['planned_bottom_gap_mm'])
            return
        delta = self.final[:3, 3] - table['final'][:3, 3]
        self.route.update(table_place=down, table_retreat=up)
        table['final'] = self.final
        job.update(table_setdown_delta_mm=(delta * 1000).tolist(), table_setdown_compute_s=seconds)
        self.node.log('MTC_TABLE_FEEDBACK_APPLIED', side=self.node.side, seconds=seconds,
                      delta_mm=job['table_setdown_delta_mm'])

    def close(self):
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)


def setdown_paths(node, route, released, attachment, joints, final, scaling):
    """Solve only the loaded descent and empty withdrawal, off the motion thread."""
    started = time.monotonic()
    # Use the future carry endpoint and real closed fingers, never the current
    # arm pose at the scale. The static scene and the rest of the plan stay put.
    # Only joint positions change. Avoid serializing both grippers' meshes
    # twice per handoff just to copy them back into the service request.
    bare = copy.copy(released.robot_state)
    bare.attached_collision_objects = []
    start = node.pick_end_state(bare, route['table_carry'])
    start.attached_collision_objects = released.robot_state.attached_collision_objects
    replace_payload(start, [attachment])
    for i, name in enumerate(start.joint_state.name):
        if name.startswith(node.side + '_gripper_joint'):
            start.joint_state.position[i] = model_finger_position(node.side, joints[name])
    down = node.pick_cartesian(start, final, scaling=scaling, max_step=.004, compact=True)
    # The original release scene already contains the box at the requested
    # *object* pose and open fingers. Only the arm endpoint has changed.
    scene = copy.copy(released)
    scene.robot_state = node.pick_end_state(bare, down)
    scene.robot_state.attached_collision_objects = released.robot_state.attached_collision_objects
    end = route['table_retreat'].joint_trajectory
    goal = dict(zip(end.joint_names, end.points[-1].positions))
    retreat = fk(node.model, goal)[node.side + '_tcp']
    up = node.point_retreat(scene, retreat, scaling=scaling, max_step=.004, compact=True)
    # Match the handoff convention used by the Cartesian camera return.
    path = up.joint_trajectory
    validate_start(path.joint_names, path.points[-1].positions, goal, tolerance=.001)
    path.points[-1].positions = [goal[k] for k in path.joint_names]
    return down, up, time.monotonic() - started
