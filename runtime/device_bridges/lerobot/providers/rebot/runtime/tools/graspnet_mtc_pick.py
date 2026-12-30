"""One stationary wrist exposure, MTC approach, contact-gated lift, then hold."""
import copy
import json
import math
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from moveit_msgs.msg import DisplayTrajectory, RobotTrajectory
from moveit_msgs.srv import GetPlanningScene
from rclpy.serialization import deserialize_message, serialize_message
from scipy.spatial.transform import Rotation

from grasp_mtc_bridge import MAX_CAPTURE_AGE, _pose
from grasp_overhead import (capture_table, check_stationary, verify_wrist_target, open_jaw_aperture,
                            fits_open_jaws, check_between_fingers)
from rebot_vr_mock.specimen_verification import VerificationStopped
from grasp_pick import other_arm, copy_robot_state
from grasp_support_scene import validate_support_scene
from moveit_motion import request as planning_request
from rebot_vr_mock.gripper_coordinates import motor_to_finger
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.grasp_search import Region, detect_specimen, observation_candidates

ROOT = Path(__file__).resolve().parents[1]
TABLE_APPROACH_DEG = 45.


def plan_segments(node, phase, **goals):
    """Bound each native graph's size without dropping remaining candidates."""
    candidates = goals.get('candidates')
    if not candidates or phase not in ('transfer', 'weigh_transfer', 'printer_pick_home', 'approach'):
        return _plan_segments_once(node, phase, **goals)
    if phase == 'printer_pick_home' and goals.get('on_pick') is not None:
        return _plan_segments_once(node, phase, **goals)
    # One resident queue shares a scene even beyond the per-graph row limit.
    # Preserve authored Alternatives and ordered multi-branch transfers.
    worker = getattr(node, 'pick_planner', None)
    spec = goals.get('mtc') or {}
    queued = (getattr(worker, 'candidate_queue', False) is True
              and spec.get('strategy', 'fallbacks') == 'fallbacks'
              and (phase == 'printer_pick_home' or len(spec.get('branches', ())) <= 1))
    # Only scale transfers have the paired scale/UTM goals used by the ranker.
    if phase == 'weigh_transfer' and spec.get('grasp_profile') != 'held_place' and len(candidates) > 1:
        # New workers can rank and solve a single graph on the same snapshot.
        # Keep global stable ranking before chunking larger candidate sets.
        fused = (queued or len(candidates) <= 60) and getattr(worker, 'plan_after_rank', False) is True
        options = dict(plan_after_rank=True) if fused else {}
        ranked = _plan_segments_once(node, phase, **dict(goals, rank_only=True, **options))
        if fused and isinstance(ranked, tuple):
            summary = ranked[2]['ranking']
            node.log('MTC_WEIGH_GOALS_RANKED', candidates=len(candidates), **summary)
            return ranked
        candidates = ranked['candidates']
        node.log('MTC_WEIGH_GOALS_RANKED', candidates=len(candidates),
                 unique_goals=ranked['unique_goals'], feasible_pairs=ranked['feasible_pairs'])
    if queued:
        if node.stop_event.is_set():
            raise InterruptedError('MTC planning canceled')
        return _plan_segments_once(node, phase, **dict(goals, candidates=candidates))
    last_error = None
    for start in range(0, len(candidates), 60):
        if node.stop_event.is_set():
            raise InterruptedError('MTC planning canceled')
        try:
            return _plan_segments_once(node, phase, **dict(goals, candidates=candidates[start:start+60]))
        except RuntimeError as error:
            if not str(error).startswith('MTC planning failed:'):
                raise
            last_error = error
    raise last_error


def apply_pick_preview(scene, preview_object):
    # Include the same fixed, non-payload returns that ApplyPlanningScene
    # installs, without assigning the fingers contact with those obstacles.
    from moveit_msgs.msg import CollisionObject
    changes = preview_object.world.collision_objects
    updated = {o.id for o in changes}
    if not changes or len(updated) != len(changes) or any(
            getattr(o, 'operation', CollisionObject.ADD) not in (CollisionObject.ADD, CollisionObject.REMOVE)
            for o in changes):
        raise ValueError('Invalid pickup preview scene diff')
    scene.world.collision_objects = [o for o in scene.world.collision_objects if o.id not in updated] + [
        o for o in changes if getattr(o, 'operation', CollisionObject.ADD) == CollisionObject.ADD]
    scene.allowed_collision_matrix = preview_object.allowed_collision_matrix


def load_continuous_paths(host, result):
    """Read exactly the blended trajectory and validation pieces the worker wrote."""
    if result.get('continuous_segments'):
        result['_continuous_paths'] = {item['targets'][0]:dict(targets=item['targets'],
                trajectory=deserialize_message((host / f"continuous-{index}.cdr").read_bytes(), RobotTrajectory),
                **({'validation_paths': [deserialize_message(
                    (host / f"continuous-{index}-validation-{part}.cdr").read_bytes(), RobotTrajectory)
                    for part in range(item['validation_segments'])]} if item.get('validation_segments') else {}))
                for index,item in enumerate(result['continuous_segments'])}


def _plan_segments_once(node, phase, *, preview_object=None, trajectory_to_check=None,
                  measured_start=None, scene_override=None, held_paths=None, home_path=None,
                  supports=(), on_pick=None, publish_path=True, empty_return=None, **goals):
    started_at = time.monotonic()
    if not publish_path or phase in ('home', 'held_home', 'lift'):
        goals['execution_only'] = True
    if scene_override is None:
        if callable(getattr(node, 'route_scene', None)):
            scene = node.route_scene()
        else:
            req = GetPlanningScene.Request()
            req.components.components = 1023
            scene = node.pick_service(node.pick_scene, req).scene
    else:
        # Only the start state and the world object list are edited below.
        # Collision meshes can be shared until the request is serialized.
        scene = copy.copy(scene_override)
        scene.robot_state = copy_robot_state(scene_override.robot_state)
        scene.world = copy.copy(scene_override.world)
    # A paired return is nested in a live pickup request. That request
    # checks the surface before planning and again before releasing its result.
    if empty_return is None:
        node.require_current_surface()
    # The native lane already checked these same fixture objects on entry.
    # Refresh if the preview replaced a support, even with the same ID.
    if empty_return is None or getattr(node.pick_planner, 'checked_region', None) != node.region:
        validate_support_scene(scene, node.region)
    for support in supports:
        validate_support_scene(scene, support)
    if measured_start is not None:
        for i, name in enumerate(scene.robot_state.joint_state.name):
            if name in measured_start:
                scene.robot_state.joint_state.position[i] = measured_start[name]
        scene.robot_state.is_diff = False
    elif scene_override is None:
        scene.robot_state = node.pick_live_start(scene.robot_state)
    if preview_object is not None:
        # The physical sequence opens before the approach. Model that opening
        # only on the private preview scene.
        joints = scene.robot_state.joint_state
        for suffix in (("_gripper_joint1", "_gripper_joint2") if phase in ("approach", "transfer", "printer_pick_home") or goals.get("return_home") else ()):
            name = node.side + suffix
            upper = float(node.model.find(f"joint[@name='{name}']/limit").get("upper"))
            joints.position[joints.name.index(name)] = min(upper, motor_to_finger(node.side, open_position(node.side)))
        apply_pick_preview(scene, preview_object)
    from connected_pick import ContinuationLane, plan_connected
    planner = getattr(node, 'pick_planner', None)
    parent = planner.folder if isinstance(planner, ContinuationLane) else ROOT / ".runtime/task-console"
    if on_pick is not None:
        goals['connected_route'] = True
    with TemporaryDirectory(prefix="graspnet-mtc-", dir=parent) as folder:
        host = Path(folder)
        mounted = "/data/" + host.name
        if isinstance(planner, ContinuationLane) and planner.same_world(scene, retreat=phase == "validate_retreat"):
            goals['reuse_pickup_world'] = True
            (host / "state.cdr").write_bytes(serialize_message(scene.robot_state))
            (host / "acm.cdr").write_bytes(serialize_message(scene.allowed_collision_matrix))
        else:
            (host / "scene.cdr").write_bytes(serialize_message(scene))
        if empty_return is not None:
            opened, retreat = empty_return
            if (phase != 'validate_transfer' or not goals.get('reuse_pickup_world') or
                    len(retreat) != 3 or not goals.get('platen_sweeps')):
                raise ValueError('Invalid paired return request')
            goals['empty_return'] = True
            (host / 'open.cdr').write_bytes(serialize_message(opened))
            for i, path in enumerate(retreat):
                (host / f'empty-{i}.cdr').write_bytes(serialize_message(path))
        if held_paths is not None:
            goals['held_segment_count'] = len(held_paths)
        if home_path is not None:
            goals['include_home'] = True
            (host / "home.cdr").write_bytes(serialize_message(home_path))
        if phase in ("transfer", "weigh_transfer"):
            request = planning_request(np.eye(4), node.side)
            goals.setdefault('joint_velocity_scale', request.max_velocity_scaling_factor)
            goals.setdefault('joint_acceleration_scale', request.max_acceleration_scaling_factor)
        (host / "request.json").write_text(json.dumps(dict(side=node.side, phase=phase, preview=preview_object is not None, **goals), allow_nan=False))
        if trajectory_to_check is not None:
            (host / "lift.cdr").write_bytes(serialize_message(trajectory_to_check))
        if held_paths is not None:
            for i, path in enumerate(held_paths, start=2):
                (host / f"segment-{i}.cdr").write_bytes(serialize_message(path))
        prepared_at = time.monotonic()
        if planner is not None:
            if on_pick is not None:
                plan_connected(planner, host, mounted, node.stop_event.is_set, on_pick)
            else:
                planner.plan(mounted, node.stop_event.is_set)
            if 'platen_sweeps' in goals and not planner.platen_sweeps:
                raise RuntimeError('Native planner changed during platen validation. Retry the pickup.')
        else:
            node.subprocess(["docker", "exec", "rebot-task-console", "bash", "-ec",
                'source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; source /opt/rebot-bt/install/setup.bash; '
                'python3 /workspace/console/runtime/planning_parameters.py --node-name graspnet_pick_planner '
                '--output "$1/params.yaml"; exec ros2 run rebot_bt_console graspnet_pick_plan "$1" '
                '--ros-args --params-file "$1/params.yaml"', "pick", mounted], float('inf'))
        if callable(getattr(node, 'log', None)):
            node.log('MTC_NATIVE_PLAN_TIMING', phase=phase, candidates=len(goals.get('candidates', ())),
                     rank_only=bool(goals.get('rank_only')), prepare_s=prepared_at-started_at,
                     native_s=time.monotonic()-prepared_at)
        if phase in ("validate_lift", "validate_transfer", "validate_retreat"):
            if empty_return is None:
                node.require_current_surface()
            return
        result = json.loads((host / "result.json").read_text())
        if result.get('candidate_planning') and callable(getattr(node, 'log', None)):
            node.log('MTC_CANDIDATE_PLANNING', phase=phase, winner=result['index'],
                     curobo=result.get('curobo'), **result['candidate_planning'])
        if goals.get('rank_only') and 'segments' not in result:
            return result
        if phase in ("transfer", "weigh_transfer"):
            count = result["segments"]
            limit = 14
            if phase == 'weigh_transfer' and (goals.get('mtc') or {}).get('table_regrasp'):
                # An optional second HOME is an arm segment even when blended into carry.
                limit = max(sum('target' in s and s['solver'] != 'joint' for s in b['stages'])
                            for b in goals['mtc']['branches'])
            if type(count) is not int or not 0 <= count <= limit or ("mtc" not in goals and count != 6):
                raise RuntimeError("Invalid MTC transfer trajectory count")
        elif phase == "printer_pick_home":
            count = result["segments"] if "mtc" in goals else 5
        elif phase == "approach":
            count = 3 if preview_object is not None else 2
        else:
            count = 2 if goals.get("return_home") else 1
        if result["segments"] != count:
            raise RuntimeError("Incomplete MTC pick trajectory")
        paths = [deserialize_message((host / f"segment-{i}.cdr").read_bytes(), RobotTrajectory)
                 for i in range(count)]
        load_continuous_paths(host, result)

    node.require_current_surface()
    if publish_path and (phase in ("observe", "weigh_transfer") or preview_object is not None):
        node.paths.publish(DisplayTrajectory(model_id=scene.robot_model_name, trajectory_start=scene.robot_state, trajectory=paths))
    if phase in ("transfer", "printer_pick_home", "weigh_transfer"):
        return result["index"], paths, result
    return result["index"], paths


def check_capture(node, captured_at, reference):
    _, current = node.state(True)
    if not 0 <= time.time() - captured_at <= MAX_CAPTURE_AGE:
        raise RuntimeError("Wrist capture expired; capture the specimen again")
    for name, angle in reference.items():
        if "_gripper_" not in name and not abs(current[name] - angle) <= .02:
            raise RuntimeError("An arm moved after the wrist capture; capture again")


def observation_goals(region, tcp_camera):
    # Interleave the five viewpoints so their first wrist rolls all fit in the MTC budget.
    inverse_mount = np.linalg.inv(tcp_camera)
    cameras = []
    seen = set()
    for batch in zip(*(observation_candidates(region, i) for i in range(5))):
        for camera in batch:
            key = tuple(camera.round(6).flat)
            if key not in seen:
                seen.add(key)
                cameras.append(camera)
            if len(cameras) == 30:
                break
        if len(cameras) == 30:
            break
    return [dict(index=i, target=_pose(camera @ inverse_mount)) for i, camera in enumerate(cameras)]


def observation_plan(node):
    node.assert_scan_empty()
    _, joints = node.state(True)
    node.pick_right = {k: v for k, v in joints.items() if k.startswith(other_arm(node) + "_")}
    views = observation_goals(node.region, node.tcp_camera)
    node.phase = "OBSERVATION_PLANNING"
    view, (path,) = plan_segments(node, "observe", candidates=views)
    if not 0 <= view < len(views):
        raise RuntimeError("Unexpected MTC viewpoint")
    node.phase = "OBSERVATION_PLANNED"
    node.detail = f"MTC planned wrist view #{view} of the search region; no specimen selected"
    node.log("MTC_OBSERVATION_PLANNED", region=node.region.dump(), viewpoint=view)
    return path


def level_grasp_angles(tcp, specimen):
    """TCP +X approaches; +Y closes the jaws. The fitted box axes give face normals."""
    x, y = tcp[:3, :2].T
    normal = specimen[:3, 2]
    down = math.degrees(math.acos(np.clip(-x @ normal, -1., 1.)))
    level = math.degrees(math.asin(np.clip(abs(y @ normal), 0., 1.)))
    face = math.degrees(math.acos(np.clip(np.max(abs(specimen[:3, :2].T @ y)), 0., 1.)))
    return down, level, face


def level_grasp(tcp, specimen):
    down, level, face = level_grasp_angles(tcp, specimen)
    return abs(down - TABLE_APPROACH_DEG) <= 5. and level <= 3. and face <= 8.


def table_diagonal_grasp(target, specimen, base):
    down, level, face = level_grasp_angles(target, specimen)
    if down >= 90. or level > 3. or face > 8.:
        return None
    normal = specimen[:3, 2]
    # Keep GraspNet's fingertip point and closing axis. Project out the
    # allowed small jaw roll before setting the approach pitch.
    jaw = target[:3, 1] - (target[:3, 1] @ normal) * normal
    jaw /= np.linalg.norm(jaw)
    horizontal = np.cross(jaw, normal)
    forward = target[:3, 0] @ horizontal
    if base is not None:
        from_arm = (target[:3, 3] - base) @ horizontal
        if abs(from_arm) > 1e-6:
            forward = from_arm
    if forward < 0.:
        horizontal = -horizontal
    pitch = math.radians(TABLE_APPROACH_DEG)
    insertion = math.cos(pitch) * horizontal - math.sin(pitch) * normal
    grasp = target.copy()
    grasp[:3, :3] = np.column_stack((insertion, jaw, np.cross(insertion, jaw)))
    return grasp


def verify_grasp_path(node, joints, trajectory, *, specimen=None, insertion_axis=None):
    """Check forward insertion and optional standalone tabletop orientation."""
    origin = None
    furthest = 0.
    for waypoint in trajectory.joint_trajectory.points:
        q = dict(joints, **dict(zip(trajectory.joint_trajectory.joint_names, waypoint.positions)))
        tcp = fk(node.model, q)[node.side + "_tcp"]
        if specimen is not None and not level_grasp(tcp, specimen):
            raise RuntimeError("MTC approach/lift leaves the 45-degree parallel-grasp orientation limits")
        if insertion_axis is None:
            continue
        if origin is None:
            origin = tcp[:3, 3]
        offset = tcp[:3, 3] - origin
        forward = float(offset @ insertion_axis)
        lateral = np.linalg.norm(offset - forward * insertion_axis)
        if (lateral > .0015 or forward < furthest - .0005
                or tcp[:3, 0] @ insertion_axis < math.cos(math.radians(5.))):
            raise RuntimeError("MTC approach deviates from the gripper insertion axis")
        furthest = max(furthest, forward)
    if insertion_axis is not None and furthest <= 0.:
        raise RuntimeError("MTC approach has no forward movement along the gripper insertion axis")


def table_pick_order(candidates, base_position):
    # Favor a diagonal approach from the arm's side of the table.
    center = np.median([target[:3, 3] for _, target, _, _ in candidates], axis=0)
    radial = center[:2] - base_position[:2]
    radial /= max(np.linalg.norm(radial), 1e-9)
    pitch = math.radians(TABLE_APPROACH_DEG)
    downward = np.r_[math.cos(pitch) * radial, -math.sin(pitch)]

    def cost(i):
        row, target, _, _ = candidates[i]
        angle = np.linalg.norm(target[:3, 0] - downward)
        offset = np.linalg.norm(target[:2, 3] - center[:2])
        return angle + 8 * offset - .12 * np.clip(row[0], 0, 2)

    return sorted(range(len(candidates)), key=cost)


def merge_grasp_choices(preferred, alternatives, limit=None):
    """Preserve the previous first-batch order, then retain every remaining pose."""
    if limit is not None and limit <= 0:
        return [], {}
    first, second = preferred[0], alternatives[0]
    budget = 60 if limit is None else limit
    count = min(len(first), max(1, budget // 2)) if first and second else min(len(first), budget)
    selected = [(preferred, c) for c in first[:count]]
    selected += [(alternatives, c) for c in second[:budget-len(selected)]]
    selected += [(preferred, c) for c in first[count:count+budget-len(selected)]]
    if limit is None:
        used = {(id(pool), choice['index']) for pool, choice in selected}
        selected += [(pool, choice) for pool in (preferred, alternatives) for choice in pool[0]
                     if (id(pool), choice['index']) not in used]
    choices, targets = [], {}
    for pool, choice in selected:
        index = len(choices)
        choices.append(dict(choice, index=index))
        targets[index] = pool[1][choice['index']]
    return choices, targets


def plan_grasp_preferences(solve, preferred, alternatives):
    """Only a no-solution result advances to another candidate family."""
    try:
        return solve(preferred[0]), preferred
    except RuntimeError as error:
        if not str(error).startswith('MTC planning failed:'):
            raise
    fallback = alternatives()
    return solve(fallback[0]), fallback


def grasp_choices(candidates, specimen=None, dimensions=None, aperture=None, base=None, *,
                  source=None, order=None, reachable=None):
    if order is not None:
        order = tuple(order)
    preferred = _grasp_choices(candidates, specimen, dimensions, aperture, base,
                              source=source, order=order, reachable=reachable)
    if specimen is None:
        return preferred  # Preserve the successful raw GraspNet path exactly.
    alternatives = _grasp_choices(candidates, specimen, dimensions, aperture, base,
                                 source=source, order=order, reachable=reachable, align_table=False)
    return merge_grasp_choices(preferred, alternatives)


def _grasp_choices(candidates, specimen=None, dimensions=None, aperture=None, base=None, *,
                   source=None, order=None, reachable=None, align_table=True):
    # Both jaw orientations preserve the contact line. On the table also try
    # shorter straight approaches when the level wrist needs extra reach.
    half_turn = np.diag([1., -1., -1., 1.])
    if order is None:
        order = table_pick_order(candidates, base) if base is not None else range(len(candidates))
    gaps = (.08, .06, .04) if specimen is not None or source is not None else (.08,)
    choices, targets = [], {}
    count = len(candidates)
    def orientations():
        for candidate in order:
            g, target, pre, _ = candidates[candidate]
            if not 0 < g[1] <= .08:
                continue
            if specimen is not None and align_table:
                target = table_diagonal_grasp(target, specimen, base)
                if target is None:
                    continue
            for flipped, rotation in enumerate((np.eye(4), half_turn)):
                grasp = target @ rotation
                yield candidate, flipped, rotation, pre, grasp

    stream = orientations()
    batch = getattr(reachable, '__dict__', {}).get('batch')
    if batch is not None:
        stream = list(stream)
        answers = iter(batch([item[-1] for item in stream]))
    for candidate, flipped, rotation, pre, grasp in stream:
        if batch is not None:
            if not next(answers):
                continue
        elif reachable is not None and not reachable(grasp):
            continue
        if aperture and not fits_open_jaws(specimen, dimensions, grasp, aperture):
            continue
        for variant, gap in enumerate(gaps):
            if specimen is None and source is None:
                approach = pre @ rotation
            else:
                approach = grasp.copy()
                approach[:3, 3] -= gap * grasp[:3, 0]
            if source is not None and not source.approach_clear(grasp, approach):
                continue
            index = candidate + (flipped + 2 * variant) * count
            targets[index] = (candidate, grasp, bool(flipped), gap)
            choices.append(dict(index=index, pregrasp=_pose(approach), grasp=_pose(grasp)))
    return choices, targets

def confirm_full_open(node):
    deadline = time.monotonic() + 4
    while True:
        state, _ = node.pick_check()
        angle = state["raw"][node.side][6]
        if abs(angle - open_position(node.side)) <= math.radians(5):
            node.log("FULL_OPEN_CONFIRMED", motor_deg=math.degrees(angle))
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("Gripper did not reach the full-open motor preset")
        time.sleep(.05)


def scan_table_wrist(node, overhead, joints, specimen):
    """Plan the wrist observation and return before sending either trajectory."""
    focus = Region(x=overhead["world_center"][0], y=overhead["world_center"][1],
                   size=.12, surface="table")
    goals = observation_goals(focus, node.tcp_camera)
    _, (outbound, home) = plan_segments(node, "observe", candidates=goals,
                                        preview_object=specimen, return_home=True, publish_path=False)
    lease = getattr(node, "route_lease_token", None)
    if lease:
        for path in (outbound, home):
            path.joint_trajectory.header.frame_id = "object-scan:" + lease
    wrist = getattr(node, "wrist_capture", None)
    if wrist is not None:
        wrist.wait_ready(node.stop_event.is_set)
    check_capture(node, overhead["time"], joints)
    node.pick_gripper(True)
    confirm_full_open(node)
    node.pick_run_trajectory(outbound, for_capture=True)
    try:
        return node.capture(0, infer=False, defer_analysis=True)
    finally:
        node.pick_run_trajectory(home)


def run_pick(node, *, preview):
    if node.a.grasp_backend != "graspnet":
        raise RuntimeError("Select and load GraspNet before starting this pick")
    node.assert_scan_empty()
    _, joints = node.state(True)
    node.pick_right = {k: v for k, v in joints.items() if k.startswith(other_arm(node) + "_")}
    node.settle(node.pick_right)
    node.phase = "CAPTURE"
    table_camera = node.region.surface in (None, "table") and (node.a.output/"tracking.enabled").is_file()
    aperture = None
    if table_camera:
        overhead = capture_table(node, joints, infer=preview)
        meta = overhead
        node.log("D555_PICK_CAPTURE", world_center=meta["world_center"])
        if not preview:
            box = node.pick_world_object(apply=False)
            folder = scan_table_wrist(node, overhead, joints, box)
            _, joints = node.pick_check()
            if max(abs(joints[f"{node.side}_joint{i}"]) for i in range(1,7)) > math.radians(3):
                raise RuntimeError("Scan return did not reach measured home")
            node.inference_reference = joints
            aperture = open_jaw_aperture(folder, node.tcp_camera)
            node.log("OPEN_JAW_DEPTH", gap_mm=(aperture[1]-aperture[0])*1000, tip_x_mm=aperture[2]*1000)
            node.add_capture(folder,0)
            node.infer_fused(yaw_samples=12, sample_tilts=True)
            meta = node.capture_frames[-1]["meta"]
            node.log("WRIST_CAPTURE_HOME", points=int(node.fused[2].sum()))
    else:
        folder = node.capture(0)
        meta = node.capture_frames[-1]["meta"]
        with np.load(folder / "rgbd.npz") as frame:
            detected = detect_specimen(frame["color"], frame["xyz"], np.array(meta["world_camera"]),
                                       node.region, require_unique=True)
        if not detected["mask"].any():
            raise RuntimeError("No unique specimen in the wrist camera ROI")
    table_preferred = node.region.surface in (None, "table")
    preview_object = node.pick_world_object(apply=False) if node.candidates else None
    base = fk(node.model, joints)[node.side + "_base_link"][:3, 3] if table_preferred and node.candidates else None
    choices, targets = grasp_choices(node.candidates, node.specimen_world if table_preferred else None,
                                    node.pick_object.primitives[0].dimensions if aperture else None, aperture, base)
    if not choices:
        raise RuntimeError("GraspNet found no valid specimen grasp in the selected region")
    check_capture(node, meta["time"], joints if table_camera else meta["joints"])
    node.require_current_surface()
    node.phase = "PICK_PLAN"
    winner, steps = plan_segments(node, "approach", candidates=choices, preview_object=preview_object, publish_path=preview)
    if winner not in targets:
        raise RuntimeError("MTC returned an unknown candidate")
    candidate, target, reversed_jaw, approach_gap = targets[winner]
    from grasp_candidate_display import select_planned_grasp
    select_planned_grasp(node, candidate, target)
    if table_preferred:
        verify_grasp_path(node, joints, steps[1], insertion_axis=target[:3, 0])
        node.log("GRASP_ORIENTATION", angles_deg=level_grasp_angles(target, node.specimen_world))
    node.log("GRASPNET_MTC_APPROACH", index=candidate, jaw_reversed=reversed_jaw, approach_gap_m=approach_gap,
             preview=preview)
    check_capture(node, meta["time"], joints if table_camera else meta["joints"])
    if preview:
        node.phase = "PICK_PLANNED"
        node.detail = f"MTC planned candidate #{candidate}, approach and a 50 mm lift with simulated open jaws"
        return

    if len(steps) != 3:
        raise RuntimeError("Approach and payload lift must be planned before motion")
    if table_camera:
        check_stationary(overhead, capture_table(node, joints, infer=False, check_only=True))
    node.pick_world_object(apply=True)
    if aperture is None:
        node.pick_gripper(True)
    else:
        confirm_full_open(node)
    check_capture(node, meta["time"], joints if table_camera else meta["joints"])
    node.phase = "PICK_APPROACH"
    node.pick_run_trajectory(steps[0], for_capture=bool(table_camera))
    if table_camera:
        try:
            verify_wrist_target(node)
        except (RuntimeError, ValueError, OSError) as error:
            node.go_home("home_" + node.side)
            raise RuntimeError(f"Pregrasp wrist check failed; returned home: {error}") from error
    node.pick_run_trajectory(steps[1], for_capture=bool(aperture))
    _, joints = node.pick_check()
    tcp = fk(node.model, joints)[node.side + "_tcp"]
    distance = np.linalg.norm(tcp[:3, 3] - target[:3, 3])
    angle = Rotation.from_matrix(tcp[:3, :3].T @ target[:3, :3]).magnitude()
    if not (distance <= .008 and angle <= math.radians(5)):
        node.go_home("home_" + node.side)
        raise RuntimeError("Measured TCP missed the grasp; returned home before closing")
    if aperture:
        try:
            confirm_full_open(node)
            check_between_fingers(node, aperture)
        except (RuntimeError, ValueError, OSError) as error:
            node.go_home("home_" + node.side)
            raise RuntimeError(f"Before-close check failed; returned home: {error}") from error
    node.phase = "PICK_CLOSE"
    try:
        contact = node.pick_gripper(False)
    except VerificationStopped:
        if (node.verification or {}).get("outcome") == "failure":
            node.go_home("home_" + node.side)
        raise
    if not contact:
        node.go_home("home_" + node.side)
        raise RuntimeError("No gripper contact; returned home without a lift")
    _, joints = node.pick_check()
    before = fk(node.model, joints)[node.side + "_tcp"]
    node.pick_attach_object()
    node.phase = "PICK_LIFT"
    plan_segments(node, "validate_lift", trajectory_to_check=steps[2])
    node.pick_run_trajectory(steps[2], for_capture=True)
    node.verify_lift(before, node.specimen_world, node.pick_object.primitives[0].dimensions)
    node.phase = "PICK_DONE"
    node.detail = f"GraspNet candidate #{candidate}; observed specimen after 50 mm lift, gripper holding"
