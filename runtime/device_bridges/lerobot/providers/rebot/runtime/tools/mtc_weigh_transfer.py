"""Existing MTC execution endpoints for a preplanned held scale/UTM route."""
def reference_frames(node, state, seeds):
    from rebot_vr_mock.grasp_geometry import fk
    joints = dict(zip(state.joint_state.name, state.joint_state.position))
    return {stage: fk(node.model, dict(joints, **{
        f'{node.side}_joint{i+1}': value for i,value in enumerate(seed)}))[node.side+'_tcp']
        for stage,seed in seeds.items()}


def execute_weigh_steps(steps, *, move, gripper, scene_action, read_weight, continuous=None):
    """Dispatch the saved stage sequence; a plan never invents a weight result."""
    weight = None
    consumed = set()
    for step in steps:
        if step.get('target') in consumed:
            continue
        if step.get('operation') == 'read_weight':
            weight = read_weight(step['timeout_s'])
        elif 'action' in step:
            scene_action(step['action'])
        elif step.get('target') in ('scale_open', 'open'):
            gripper(True)
        elif step.get('target') == 'scale_close':
            if not gripper(False):
                raise RuntimeError('Regrasp contact was not detected')
        else:
            move(step['target'])
            if continuous and step['target'] in continuous:
                consumed.update(continuous[step['target']]['targets'][1:])
    return weight


def run_weigh_transfer(node, job, *, scene_override=None, plan_only=False):
    import copy
    import json
    import time
    from contextlib import ExitStack
    import numpy as np
    from moveit_msgs.msg import PlanningScene
    from moveit_msgs.srv import ApplyPlanningScene
    from grasp_mtc_bridge import _pose
    from grasp_place import matrix
    from scan_motion import pose
    from graspnet_mtc_pick import plan_segments
    from held_place import attachment_geometry, supported_release_scene
    from held_route_bridge import environment_snapshot
    from moveit_motion import rviz_planning_scaling
    from mtc_transfer import native_support, set_phase, support_signature
    from rebot_tasks.mtc_spec import validate_spec
    from rebot_vr_mock.gripper_assets import contact_names, replace_payload
    from rebot_vr_mock.gripper_coordinates import model_finger_position, motor_to_finger
    from rebot_vr_mock.gripper_width import open_position
    from scale_transfer_geometry import (POSE_TARGETS, scale_transfer_candidates, LEFT_SCALE_CARRY_SEED,
        LEFT_UTM_CARRY_SEED, RIGHT_SCALE_CARRY_SEED, RIGHT_UTM_CARRY_SEED)
    from scale_weigh import CasScale, ScaleReadError, collect_stable_weight
    from utm_specimen_faces import PLACE_HEIGHTS, PLACE_YAWS, CARRY_IK_SEED, PREGRASP_IK_SEED
    from mtc_continuation import continuation_key, resolve_execution

    physical = job['operation'] == 'run' and not plan_only
    spec = validate_spec(job['mtc'], physical=job['operation'] == 'run')
    if plan_only:
        if node.side != job['side']:
            raise RuntimeError('Continuation arm changed during pickup')
    else:
        node.select_arm(job['side'])
        _, joints = node.state(physical)
        node.pick_right = {key:value for key,value in joints.items() if key.startswith(node.other+'_')}
    job['assigned_side'] = node.side
    handoff_at = time.monotonic()
    if physical and getattr(node, 'prepared_continuations', {}) and not job.get('run_id'):
        # Resolve the active execution on a private copy while reading the
        # current world. No route can be reused until both have completed.
        from concurrent.futures import ThreadPoolExecutor
        identity = dict(job)
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='mtc-run-id') as pool:
            pending = pool.submit(resolve_execution, identity)
            scene = scene_override if scene_override is not None else node.route_scene()
            pending.result()
        if identity.get('run_id'):
            job['run_id'] = identity['run_id']
    else:
        scene = scene_override if scene_override is not None else node.route_scene()
    scene_at = time.monotonic()
    if physical:
        scene.robot_state = node.pick_live_start(scene.robot_state)
    attached, relative, dimensions = attachment_geometry(scene.robot_state, node.side)
    if node.specimen_world is None:
        raise RuntimeError('Held specimen observation is unavailable')
    reference = np.asarray(node.specimen_world).copy()
    scale, _ = node.read_search_surface('scale_pan')
    destination, _ = node.read_search_surface('utm_platen')
    support_values = {region.surface:support_signature(region) for region in (scale,destination)}
    checked_at = 0.
    def check_support(*, force=True):
        nonlocal checked_at
        if not force and time.monotonic()-checked_at < .2:
            return
        checked_at=time.monotonic()
        for name, expected in support_values.items():
            current, _ = node.read_search_surface(name)
            if not np.allclose(support_signature(current), expected, atol=.001, rtol=0):
                raise RuntimeError(f'{name} moved during the scale continuation')

    if physical:
        reader = node.make_scale_reader() if hasattr(node, 'make_scale_reader') else CasScale()
    opened = model_finger_position(node.side, motor_to_finger(node.side, open_position(node.side)))
    node.pick_open_fingers = {node.side+f'_gripper_joint{i}':opened for i in (1,2)}
    closed = .5 * float(np.abs(relative[1,:3]) @ dimensions)
    velocity, acceleration = rviz_planning_scaling()
    environment = environment_snapshot(scene)
    cached = getattr(node, 'prepared_continuations', {}).pop(continuation_key(job), None) if physical else None
    reused_route = False
    # An already solved route belongs to this execution and this attachment.
    # A connected pickup has already solved its complete continuation. Never
    # start another search while holding the specimen if that plan is invalid.
    if (cached is not None and cached['spec'] == spec and cached['environment'] == environment
            and cached['scaling'] == (velocity, acceleration)
            and all(np.array_equal(cached['supports'][name], value) for name, value in support_values.items())
            and np.allclose(cached['relative'], relative, atol=.001, rtol=0)
            and np.allclose(cached['dimensions'], dimensions, atol=1e-6, rtol=0)):
        winner, paths, report = cached['solution']
        placements = cached['placements']
        reused_route = True
        node.log('MTC_CONTINUATION_REUSED', side=node.side, node_id=job.get('node_id'),
                 scene_and_identity_s=scene_at-handoff_at, match_s=time.monotonic()-scene_at)
    else:
        if cached is not None:
            raise RuntimeError('Preplanned continuation changed; retain existing recovery state instead of replanning while holding the specimen')
        set_phase(node, 'PLANNING', f'{node.side}: plan scale placement, weighing, regrasp, UTM and home')
        choices, placements = scale_transfer_candidates(relative, reference, dimensions, scale, destination,
            node.side, closed, placement_yaws=PLACE_YAWS, placement_heights=PLACE_HEIGHTS, aligned_placements=True,
            # Also try the table route's lower transit level. Neither the
            # release height nor the saved withdrawal offset changes.
            approach_heights=(.033, .055) if plan_only else (.055,),
            scale_entry_search=plan_only,
            preferred_frames=reference_frames(node, scene.robot_state, {
                'scale_carry': PREGRASP_IK_SEED if node.side == 'right' else LEFT_SCALE_CARRY_SEED,
                'carry': CARRY_IK_SEED if node.side == 'right' else LEFT_UTM_CARRY_SEED}))
        for choice in choices:
            if node.side == 'right':
                choice.setdefault('scale_carry_seed', RIGHT_SCALE_CARRY_SEED)
                choice.setdefault('carry_seed', RIGHT_UTM_CARRY_SEED)
            else:
                choice.setdefault('scale_carry_seed', LEFT_SCALE_CARRY_SEED)
                choice.setdefault('carry_seed', LEFT_UTM_CARRY_SEED)
            # The native scale_front solver tries incoming joints first. Give
            # its fallback a different, arm-specific seed for the same goal.
            choice.setdefault('scale_front_seed', choice['scale_carry_seed'])
            for name in (*POSE_TARGETS, 'scale_settled_pose', 'scale_regrasp_pose', 'object_settled_pose'):
                choice[name] = _pose(choice[name])
        winner, paths, report = plan_segments(node, 'weigh_transfer', scene_override=scene, publish_path=not plan_only and not physical,
            candidates=choices, mtc=spec, open_finger=opened, source_support=native_support(scale),
            destination_support=native_support(destination), supports=(scale,destination),
            joint_velocity_scale=velocity, joint_acceleration_scale=acceleration,
            cartesian_velocity_scale=velocity, cartesian_acceleration_scale=acceleration)
    names = report['arm_stages']
    route = dict(zip(names, paths, strict=True))
    placement = placements[winner]
    branch_ids = {stage['id'] for stage in report['mtc_graph']['stages'] if stage.get('type')=='SerialContainer'}
    branch = next(branch for branch in spec['branches'] if branch['id'] in branch_ids)
    expected = [step['target'] for step in branch['stages'] if step.get('target') in (*POSE_TARGETS,'home_transit','home')]
    if names != expected:
        raise RuntimeError('Returned scale route differs from saved MTC stages')
    job.update(mtc_graph=report['mtc_graph'], plan_complete=True, weight_g=None,
               measurement_state='pending' if physical else 'not_executed')
    node.log('MTC_WEIGH_TRANSFER_PLANNED', side=node.side, candidate=winner, stages=names,
             reused_route=reused_route,
             scale_point=placement['scale_point'].tolist(), utm_point=placement['point'].tolist(),
             scale_pan_center=[scale.x, scale.y, scale.z], scale_xy_reference='fingertip_tcp',
             dimensions_m=placement['dimensions'].tolist(),
             tcp_specimen=placement['relative'].tolist(),
             regrasp_tcp_specimen=placement['regrasp_relative'].tolist(),
             regrasp_reference='calibrated_pickup',
             utm_tcp_z_correction_m=placement['utm_tcp_z_correction_m'],
             scale_entry_height_m=float(placement['scale']['pre'][2,3] - placement['scale']['final'][2,3]),
             scale_yaw_delta_rad=float(placement['scale']['yaw']),
             scale_release_tcp=placement['scale']['final'].tolist(),
             utm_release_tcp=placement['utm']['final'].tolist(),
             prefix_cache_hits=report.get('prefix_cache_hits', 0))
    # The accepted cached trajectory and its release geometry are one result.
    # Tiny attachment serialization differences must not rebuild that geometry
    # after the same route was already accepted above.
    prepared_scenes = cached.get('release_data') if reused_route else None
    if prepared_scenes is not None:
        release_scenes, held_attachment, contact_scenes = prepared_scenes
        node.log('MTC_RELEASE_SCENES_REUSED', side=node.side)
    else:
        # Build both release scenes from the same planned arm endpoints, as the
        # recorded table workflow does. Never refit/reobserve an object mid-route.
        preparation_started = time.monotonic()
        set_phase(node, 'PREPARING', f'{node.side}: prepare release scenes from the solved route')
        release_scenes = {}
        future = copy.copy(scene.robot_state)
        future.attached_collision_objects = []
        held_attachment = copy.deepcopy(attached)
        for name in ('scale_place','place'):
            future.attached_collision_objects = []
            future = node.pick_end_state(future,route[name])
            future.attached_collision_objects = [a for a in scene.robot_state.attached_collision_objects
                                                  if a.object.id != 'grasp_search_specimen']
            replace_payload(future,[copy.deepcopy(held_attachment)])
            stage = placement['scale' if name=='scale_place' else 'utm']
            point = placement['scale_point' if name=='scale_place' else 'point']
            release_scenes[name] = supported_release_scene(node.released_scene(
                future,stage['final'],point,scene_override=scene))
            if name == 'scale_place':
                # Match the calibrated attachment used by native MTC after
                # reclosing, without moving the open specimen off the pan.
                obj = held_attachment.object
                obj.pose = pose(placement['regrasp_relative'] @
                                np.linalg.inv(matrix(obj.primitive_poses[0])))
        node.log('MTC_RELEASE_SCENES_PREPARED', seconds=time.monotonic()-preparation_started)

        # Prepare the two ACM-only updates while the full scene is already local.
        # No whole-scene ROS round trip may sit between weighing and regrasp.
        from moveit_msgs.msg import AllowedCollisionEntry
        contact_scenes={}
        acm=copy.deepcopy(release_scenes['scale_place'].allowed_collision_matrix)
        support_id=native_support(scale)['id']
        for action,names_to_set,allowed in (
                ('scale_allow_contact',[*contact_names((node.side,),fingers_only=True),support_id],True),
                ('restore_scale_collision',[support_id],False)):
            for name in ['grasp_search_specimen',*names_to_set]:
                if name not in acm.entry_names:
                    acm.entry_names.append(name)
                    for row in acm.entry_values:row.enabled.append(False)
                    acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
            index=acm.entry_names.index('grasp_search_specimen')
            for name in names_to_set:
                other=acm.entry_names.index(name)
                acm.entry_values[index].enabled[other]=acm.entry_values[other].enabled[index]=allowed
            diff=PlanningScene(is_diff=True,allowed_collision_matrix=copy.deepcopy(acm))
            diff.robot_state.is_diff=True
            contact_scenes[action]=diff

    if not physical:
        set_phase(node,'PLANNING' if plan_only else 'PLANNED',
                  f'{node.side}: full scale/UTM route and release updates ready; no motion')
        return dict(solution=(winner, paths, report), placements=placements, spec=copy.deepcopy(spec),
                    environment=environment, supports=support_values, scaling=(velocity,acceleration),
                    relative=relative.copy(), dimensions=dimensions.copy(),
                    release_data=(release_scenes, held_attachment, contact_scenes))
    check_support()
    if not reused_route and environment_snapshot(node.route_scene()) != environment:
        raise RuntimeError('Collision geometry changed during scale route planning')

    # Continue the same measured RViz Query Goal following used during pickup.
    # The worker's busy->idle update performs the final sync after HOME.
    node.grasp_goal_side = node.side
    state = {'specimen':'held', 'release_target':'scale_place', 'clear_for_weigh':False}
    pending = node.a.output/'placement-release-pending.json'
    def check():
        owner, current = node.pick_check()
        check_support(force=False)
        if node.side in owner.get('released_sides',()):
            raise RuntimeError(f'{node.side} torque is released')
        return owner, current

    continuous = report.get('_continuous_paths', {})
    def move(target):
        joined = continuous.get(target)
        if target == 'scale_regrasp':
            state['clear_for_weigh'] = False
        set_phase(node,target.upper(),f'{node.side}: {target} on the preplanned MTC route')
        path = joined['trajectory'] if joined else route[target]
        path.joint_trajectory.header.frame_id='object-scan:'+node.route_lease_token
        settle = target in ('scale_place','scale_retreat','scale_regrasp','place','home')
        feedback=node.pick_run_trajectory(path,check=check,settle=settle)
        if target in ('scale_place','scale_regrasp','place'):
            from placement_feedback import log_placement_feedback
            at_utm=target=='place'
            pose=placement['utm']['final'] if at_utm else placement['scale']['regrasp' if target=='scale_regrasp' else 'final']
            relative=placement['relative'] if target=='scale_place' else placement['regrasp_relative']
            log_placement_feedback(node,target,feedback,pose,relative,placement['dimensions'],
                                   destination.z if at_utm else scale.z)
        if target == 'scale_retreat':
            state['clear_for_weigh'] = True
        if target=='place':
            state['release_target']='place'

    def gripper(opening):
        if not opening:
            state['specimen'] = 'unknown'
        if opening:
            check_support()
            pending.write_text(json.dumps(dict(side=node.side,job_id=job['job_id'],stage=state['release_target'])))
            node.point_release_pending=True
        return node.pick_gripper(opening)

    def change(action):
        if action in ('scale_detach','detach'):
            target='scale_place' if action=='scale_detach' else 'place'
            node.release_point_scene(release_scenes[target],{'reference':np.array(node.specimen_world)})
            node.point_release_pending=False
            pending.unlink(missing_ok=True)
            state['specimen']='on_scale' if action=='scale_detach' else 'on_utm'
        elif action=='scale_attach':
            node.pick_attach_object(attachment=copy.deepcopy(held_attachment))
            state['specimen']='held'
        elif action in ('scale_allow_contact','restore_scale_collision'):
            diff=contact_scenes[action]
            if not node.pick_service(node.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:
                raise RuntimeError('Could not update scale contact scene')

    def read(timeout):
        set_phase(node,'WEIGH',f'{node.side}: hold arm position, read mass with jaws open')
        check()
        try:
            reader.verify_ready()
            job.update(scale_profile_id=getattr(reader, 'profile_id', None),
                       scale_session_id=getattr(reader, 'session_id', None),
                       scale_revision=getattr(reader, 'profile_revision', None))
            value,samples=collect_stable_weight(reader,check=check,timeout_s=timeout)
        except ScaleReadError as exc:
            check()
            job.update(weight_g=None, measurement_state='unavailable', measurement_error=str(exc),
                       measurement_at=time.time(), weight_sequences=[])
            node.log('MTC_SCALE_UNAVAILABLE', reason=str(exc), continuing_to='utm_platen')
            set_phase(node,'WEIGH_UNAVAILABLE',f'{node.side}: weight unavailable; regrasp and continue to UTM')
            return None
        # Older readers only return sequence numbers after accepting a stable mass.
        # Missing audit fields must not interrupt the preplanned regrasp.
        samples=list(samples)
        fields=('sequence','received_at','grams','stable')
        frames=[{k:getattr(sample,k) for k in fields} for sample in samples
                if all(hasattr(sample,k) for k in fields)]
        job.update(weight_g=value,measurement_state='measured',measurement_error=None,
                   measurement_at=time.time(),weight_sequences=[s.sequence for s in samples],
                   weight_samples=frames if len(frames)==len(samples) else [])
        node.log('MTC_SCALE_MEASURED',weight_g=value,sequences=job['weight_sequences'])
        set_phase(node,'WEIGH_MEASURED',f'{node.side}: {value:g} g; regrasp and continue to UTM')
        return value

    with ExitStack() as lease:
        node.route_lease('claim')
        lease.callback(node.finish_route_lease)
        try:
            execute_weigh_steps(branch['stages'],move=move,gripper=gripper,scene_action=change,read_weight=read,continuous=continuous)
            job.update(held=False,home_reached=True,specimen_state=state['specimen'])
            mass = f'{job["weight_g"]:g} g' if job['weight_g'] is not None else 'weight unavailable'
            set_phase(node,'DONE',f'{node.side}: {mass}; placed on UTM and returned home')
        except Exception:
            job['specimen_state']=state['specimen']
            # A missing scale sample leaves the item supported, with empty jaws
            # already withdrawn. Return the empty arm rather than hold it there.
            if state['specimen']=='on_scale' and state['clear_for_weigh'] and not node.moving and not node.point_release_pending:
                lease.close()
                node.go_home('home_'+node.side)
            else:
                node.recovery_required=bool(state['specimen']=='unknown' or node.scene_has_payload or node.point_release_pending or node.moving)
            raise
