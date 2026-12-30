"""Existing MTC execution endpoints for a preplanned held scale/UTM route."""
def encode_candidate_poses(choices, names):
    """Validate and encode each distinct transform once per planning request."""
    import numpy as np
    from grasp_mtc_bridge import _pose

    # The Cartesian product repeats the same scale, table and platen poses.
    # Never round poses or retain a transform across captures or route lanes.
    encoded = {}
    for choice in choices:
        for name in names:
            matrix = np.asarray(choice[name], dtype=float)
            key = (matrix.shape, matrix.tobytes())
            if key not in encoded:
                encoded[key] = _pose(matrix)
            choice[name] = encoded[key]
    return len(encoded)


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
        elif step.get('target') in ('scale_open', 'table_open', 'open'):
            gripper(True)
        elif step.get('target') in ('scale_close', 'table_close'):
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
    from table_regrasp import TABLE_ARM_TARGETS, TABLE_OBJECT_POSES, TABLE_PLACE_TCP_Z_CORRECTION_M
    from utm_specimen_faces import PLACE_HEIGHTS, PLACE_YAWS, CARRY_IK_SEED, PREGRASP_IK_SEED
    from mtc_continuation import continuation_key, resolve_execution

    physical = job['operation'] == 'run' and not plan_only
    spec = validate_spec(job['mtc'], physical=job['operation'] == 'run')
    direct = spec.get('grasp_profile') == 'held_place'
    if direct:
        from mtc_bed_place import exterior_return
        spec = exterior_return(spec)
    final_support = 'bed' if direct else 'utm'
    table = spec.get('table_regrasp')
    arm_poses = POSE_TARGETS + (TABLE_ARM_TARGETS if table else ())
    object_poses = ('scale_settled_pose', 'scale_regrasp_pose', 'object_settled_pose')
    if table:
        object_poses += TABLE_OBJECT_POSES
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
    source, _ = node.read_search_surface('utm_platen' if direct else 'scale_pan')
    destination, _ = node.read_search_surface(job['destination'] if direct else 'utm_platen')
    support_values = {region.surface:support_signature(region) for region in (source,destination)}
    checked_at = 0.
    def check_support(*, force=True):
        nonlocal checked_at
        if not force and time.monotonic()-checked_at < .2:
            return
        checked_at=time.monotonic()
        for name, expected in support_values.items():
            current, _ = node.read_search_surface(name)
            if not np.allclose(support_signature(current), expected, atol=.001, rtol=0):
                raise RuntimeError(f'{name} moved during the held transfer')

    if physical and not direct:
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
    if cached is not None:
        matches = dict(
            task=cached['spec'] == spec, world=cached['environment'] == environment,
            scaling=cached['scaling'] == (velocity, acceleration),
            supports=all(np.allclose(cached['supports'][name], value, atol=.001, rtol=0)
                         for name, value in support_values.items()),
            relative=np.allclose(cached['relative'], relative, atol=.001, rtol=0),
            dimensions=np.allclose(cached['dimensions'], dimensions, atol=1e-6, rtol=0))
        if not all(matches.values()):
            changed = ', '.join(name for name, ok in matches.items() if not ok)
            node.log('MTC_CONTINUATION_CHANGED', side=node.side, changed=changed)
            raise RuntimeError(f'Preplanned continuation changed ({changed}). Retain the held specimen for recovery.')
        winner, paths, report = cached['solution']
        placements = cached['placements']
        reused_route = True
        node.log('MTC_CONTINUATION_REUSED', side=node.side, node_id=job.get('node_id'),
                 scene_and_identity_s=scene_at-handoff_at, match_s=time.monotonic()-scene_at)
    else:
        generation_started = time.monotonic()
        if direct:
            from mtc_bed_place import bed_candidates
            from bed_sampling import next_index
            set_phase(node, 'PLANNING', f'{node.side}: plan bed placement and HOME')
            choices, placements = bed_candidates(relative, reference, dimensions, destination, closed,
                spec.get('placement_radius_mm', 30), seed=job.get('run_id') or job.get('job_id'),
                sample_index=next_index(node.a.output, destination.surface))
            arm_poses = ('carry', 'hover', 'place', 'retreat', 'exit')
            object_poses = ('object_settled_pose',)
        else:
            set_phase(node, 'PLANNING', f'{node.side}: plan scale placement, weighing, regrasp, UTM and home')
            table_options = {}
            if table:
                yaw = job.get('printer_yaw_rad')
                if yaw is None:
                    # A standalone held transfer uses the registered bed, no new image.
                    yaw = node.read_search_surface('printer_' + node.side)[0].yaw
                table_options = dict(table_regrasp=table, printer_yaw_rad=yaw, open_finger=opened,
                                     table_tcp_z_correction_m=TABLE_PLACE_TCP_Z_CORRECTION_M)
            right_printer = next((obj for obj in scene.world.collision_objects
                                  if obj.id == 'ax4lab_printer_right_fixed'), None)
            choices, placements = scale_transfer_candidates(relative, reference, dimensions, source, destination,
                node.side, closed, placement_yaws=PLACE_YAWS, placement_heights=PLACE_HEIGHTS, aligned_placements=True,
                # Also try the table route's lower transit level. Neither the
                # release height nor the saved withdrawal offset changes.
                approach_heights=(.033, .055) if plan_only else (.055,),
                scale_entry_search=plan_only, **table_options,
                scale_clearance_yaw_deg=-5. if plan_only and right_printer is not None else None,
                right_printer_body=matrix(right_printer.pose) if plan_only and right_printer is not None else None,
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
        unique_poses = encode_candidate_poses(choices, arm_poses + object_poses)
        node.log('MTC_BED_CANDIDATES_READY' if direct else 'MTC_WEIGH_CANDIDATES_READY', candidates=len(choices), unique_poses=unique_poses,
                 seconds=time.monotonic()-generation_started)
        winner, paths, report = plan_segments(node, 'weigh_transfer', scene_override=scene, publish_path=not plan_only and not physical,
            candidates=choices, mtc={k:v for k,v in spec.items() if k != 'placement_radius_mm'},
            open_finger=opened, source_support=native_support(source),
            destination_support=native_support(destination), supports=(source,destination),
            joint_velocity_scale=velocity, joint_acceleration_scale=acceleration,
            cartesian_velocity_scale=velocity, cartesian_acceleration_scale=acceleration)
    names = report['arm_stages']
    route = dict(zip(names, paths, strict=True))
    placement = placements[winner]
    branch_ids = {stage['id'] for stage in report['mtc_graph']['stages'] if stage.get('type')=='SerialContainer'}
    branch = next(branch for branch in spec['branches'] if branch['id'] in branch_ids)
    expected = [step['target'] for step in branch['stages'] if 'target' in step and step['solver'] != 'joint']
    if names != expected:
        raise RuntimeError('Returned held route differs from saved MTC stages')
    job.update(mtc_graph=report['mtc_graph'], plan_complete=True)
    if not direct:
        job.update(weight_g=None, measurement_state='pending' if physical else 'not_executed')
    if table:
        job.update(compression_axis=table['axis'], table_point_m=placement['table_point'].tolist())
        node.log('MTC_TABLE_REGRASP_PLANNED', side=node.side, axis=table['axis'],
                 print_yaw_deg=table['print_yaw_deg'], printer_yaw_rad=placement['printer_yaw_rad'],
                 box_up_face=placement['face'], print_axis_sign=1 if placement['face']==placement['printed_face'] else -1,
                 table_point_m=job['table_point_m'],
                 table_tcp_z_correction_m=placement['table_tcp_z_correction_m'],
                 table_release_tcp=placement['table']['final'].tolist(),
                 table_settled_pose=placement['table']['object_settled'].tolist(),
                 table_tcp_specimen=placement['table_relative'].tolist(),
                 utm_settled_pose=placement['utm']['object_settled'].tolist())
    if direct:
        job['bed_point_m'] = placement['point'].tolist()
        job['bed_sample'] = placement['sample']
        node.log('MTC_BED_PLACE_PLANNED', side=node.side, candidate=winner, stages=names,
                 reused_route=reused_route, surface=destination.surface, bed_point_m=job['bed_point_m'], sample=job['bed_sample'],
                 bed_center_m=[destination.x, destination.y, destination.z],
                 entry_tcp=placement['bed']['entry'].tolist(), hover_tcp=placement['bed']['pre'].tolist(),
                 release_tcp=placement['bed']['final'].tolist())
    else:
        node.log('MTC_WEIGH_TRANSFER_PLANNED', side=node.side, candidate=winner, stages=names,
                 reused_route=reused_route,
                 scale_point=placement['scale_point'].tolist(), utm_point=placement['point'].tolist(),
                 scale_pan_center=[source.x, source.y, source.z], scale_xy_reference='fingertip_tcp',
                 scale_tcp_offset_mm=((placement['scale']['final'][:2, 3] - [source.x, source.y])*1000).tolist(),
                 dimensions_m=placement['dimensions'].tolist(),
                 tcp_specimen=placement['relative'].tolist(),
                 regrasp_tcp_specimen=placement['regrasp_relative'].tolist(),
                 regrasp_reference='settled_scale' if table else 'calibrated_pickup',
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
        release_scenes, attachments, contact_scenes = prepared_scenes
        node.log('MTC_RELEASE_SCENES_REUSED', side=node.side)
    else:
        # Prepare each release and the subsequent TCP attachment from the
        # solved endpoints. The table leg can refine its local Cartesian
        # endpoints during transit without repeating the route search.
        preparation_started = time.monotonic()
        set_phase(node, 'PREPARING', f'{node.side}: prepare release scenes from the solved route')
        release_scenes = {}
        attachments = {}
        future = copy.copy(scene.robot_state)
        future.attached_collision_objects = []
        held_attachment = attached
        releases = [] if direct else [('scale_place', 'scale', 'scale_point', 'scale_attach', 'regrasp_relative')]
        if table:
            releases.append(('table_place', 'table', 'table_point', 'table_attach', 'table_relative'))
        releases.append(('place', final_support, 'point', None, None))
        for name, support_key, point_key, action, transform_key in releases:
            future.attached_collision_objects = []
            future = node.pick_end_state(future,route[name])
            future.attached_collision_objects = [a for a in scene.robot_state.attached_collision_objects
                                                  if a.object.id != 'grasp_search_specimen']
            replace_payload(future,[copy.deepcopy(held_attachment)])
            stage = placement[support_key]
            point = placement[point_key]
            release_scenes[name] = supported_release_scene(node.released_scene(
                future,stage['final'],point,scene_override=scene))
            if action:
                held_attachment = copy.deepcopy(attached)
                obj = held_attachment.object
                obj.pose = pose(placement[transform_key] @ np.linalg.inv(matrix(obj.primitive_poses[0])))
                attachments[action] = held_attachment
        node.log('MTC_RELEASE_SCENES_PREPARED', seconds=time.monotonic()-preparation_started)

        # Prepare ACM-only updates while the full scene is already local.
        # No whole-scene ROS round trip may sit between weighing and regrasp.
        from moveit_msgs.msg import AllowedCollisionEntry
        contact_scenes={}
        def prepare_contacts(support_name, support_id):
            acm=copy.deepcopy(release_scenes[support_name+'_place'].allowed_collision_matrix)
            for action,names_to_set,allowed in (
                    (support_name+'_allow_contact', [*contact_names((node.side,),fingers_only=True),support_id], True),
                    ('restore_'+support_name+'_collision', [support_id], False)):
                contact_scenes[action] = contact_update(acm, names_to_set, allowed)

        def contact_update(acm, names_to_set, allowed):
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
            return diff
        if not direct:
            prepare_contacts('scale', native_support(source)['id'])
        if table:
            prepare_contacts('table', 'table_top')

    if not physical:
        set_phase(node,'PLANNING' if plan_only else 'PLANNED',
                  f'{node.side}: held route and release updates ready; no motion')
        return dict(solution=(winner, paths, report), placements={winner: placement}, spec=copy.deepcopy(spec),
                    environment=environment, supports=support_values, scaling=(velocity,acceleration),
                    relative=relative.copy(), dimensions=dimensions.copy(),
                    release_data=(release_scenes, attachments, contact_scenes))
    check_support()
    if not reused_route and environment_snapshot(node.route_scene()) != environment:
        raise RuntimeError('Collision geometry changed during held route planning')

    # A live regrasp belongs to this run, never to the cached solution.
    if table:
        from table_setdown import TableSetdown
        placement = dict(placement, relative=relative, scale=dict(placement['scale']), table=dict(placement['table']))
        release_scenes = dict(release_scenes)
        setdown = TableSetdown(node, placement, route, (velocity, acceleration))

    # Continue the same measured RViz Query Goal following used during pickup.
    # The worker's busy->idle update performs the final sync after HOME.
    node.grasp_goal_side = node.side
    state = {'specimen':'held', 'release_target':'place' if direct else 'scale_place', 'clear_for_weigh':False}
    camera_return = None
    pending = node.a.output/'placement-release-pending.json'
    def check():
        owner, current = node.pick_check()
        check_support(force=False)
        if node.side in owner.get('released_sides',()):
            raise RuntimeError(f'{node.side} torque is released')
        return owner, current

    continuous = report.get('_continuous_paths', {})
    from skill_markers import mark
    def move(target):
        joined = continuous.get(target)
        if target == 'home' and camera_return and camera_return.done():
            # An unavailable/late shortcut keeps the already planned HOME path.
            # Once the move starts, never retry a trajectory on a motion error.
            try:
                result = camera_return.result()
            except Exception as exc:
                result = None
                node.log('MTC_BED_VIEW_UNAVAILABLE', reason=str(exc))
            if result:
                view, (outbound, home) = result
                if next_view(job['run_id'], ready=True) == view:
                    set_phase(node, 'OBSERVE', f'{node.side}: withdraw to the next D405 view')
                    outbound.joint_trajectory.header.frame_id = 'object-scan:'+node.route_lease_token
                    node.pick_run_trajectory(outbound, check=check, settle=True, for_capture=True)
                    if next_view(job['run_id'], ready=True) == view:
                        job['at_next_view'] = True
                        node.log('MTC_BED_VIEW_REACHED', side=node.side, frame=view['frame'])
                        return
                    # A stop request arrived in transit. The return was solved
                    # from this camera pose with the released specimen in place.
                    route['home'] = home
        if target == 'table_place':
            setdown.apply(job)
        if target == 'scale_regrasp':
            state['clear_for_weigh'] = False
        set_phase(node,target.upper(),f'{node.side}: {target} on the preplanned MTC route')
        if joined:
            mark(node, target, joined, route)
        path = joined['trajectory'] if joined else route[target]
        path.joint_trajectory.header.frame_id='object-scan:'+node.route_lease_token
        settle = target in ('scale_place','scale_retreat','scale_regrasp','table_place','table_grasp','place','home')
        feedback=node.pick_run_trajectory(path,check=check,settle=settle)
        if target in ('scale_place','scale_regrasp','table_place','place'):
            from placement_feedback import log_placement_feedback
            support = {'place': final_support, 'table_place': 'table'}.get(target, 'scale')
            goal = placement[support]['regrasp' if target == 'scale_regrasp' else 'final']
            grasp = ('relative' if direct or target == 'scale_place' else
                     'table_relative' if table and target == 'place' else 'regrasp_relative')
            z = {final_support: destination.z, 'table': 0., 'scale': source.z}[support]
            actual = log_placement_feedback(node, target, feedback, goal, placement[grasp], placement['dimensions'], z)
            if target == 'place' and not direct:
                from utm_setdown import setdown as utm_hint
                state['utm_setdown'] = utm_hint(placement, actual, destination)
            if table and target == 'scale_place' and actual is not None:
                release_scenes[target] = setdown.on_pan(actual, release_scenes[target])
        if target == 'scale_retreat':
            state['clear_for_weigh'] = True
        if target in release_scenes:
            state['release_target']=target

    def gripper(opening):
        from rebot_vr_mock.specimen_verification import VerificationStopped
        support = state['release_target'].removesuffix('_place')
        mark(node, (final_support if support == 'place' else support) + ('_open' if opening else '_close'))
        if not opening:
            state['specimen'] = 'unknown'
        if opening:
            check_support()
            pending.write_text(json.dumps(dict(side=node.side,job_id=job['job_id'],stage=state['release_target'])))
            node.point_release_pending=True
        table_close = not opening and table and support == 'table'
        try:
            success = node.pick_gripper(opening)
        except VerificationStopped:
            if not table_close or node.verification.get('reason') != 'Measured empty closure':
                raise
            node.sync_pick_gripper()
            success = False
        if table_close:
            # A transient contact can be the finger tips touching each
            # other. Reuse the feedback already collected by the gripper.
            owner, _ = node.pick_check()
            if 'raw' in owner:
                actual = motor_to_finger(node.side, owner['raw'][node.side][6])
                expected = .5 * float(np.abs(placement['table_relative'][1,:3]) @ placement['dimensions'])
                node.log('MTC_TABLE_CLOSE_WIDTH', side=node.side, measured_mm=2000*actual,
                         expected_mm=2000*expected)
                if actual < .5 * expected:
                    from table_miss import return_empty_gripper
                    from rebot_tasks.auto_reset import table_return_message
                    if return_empty_gripper(node, job, lease, 2 * actual, 2 * expected):
                        state['specimen'] = 'on_table'
                        job.update(held=False, home_reached=True)
                        raise RuntimeError(table_return_message(job['run_id']))
                    node.stop_unconfirmed_closure('failure', 'Table regrasp closed below half the expected width')
        if success and not opening and table and support == 'scale':
            setdown.measure(*node.pick_check())
        return success

    def change(action):
        if action in ('scale_detach','table_detach','detach'):
            target = state['release_target']
            node.release_point_scene(release_scenes[target],{'reference':np.array(node.specimen_world)})
            surface = {'scale_detach': 'scale', 'table_detach': 'table', 'detach': final_support}[action]
            if surface == 'bed' and placement['sample']['radius_mm'] > 0:
                from bed_sampling import confirm_placement
                try:
                    confirm_placement(node.a.output, destination.surface, placement['sample'])
                except (ValueError, OSError) as exc:
                    node.log('MTC_BED_SAMPLE_SAVE_FAILED', reason=str(exc))
            if surface == 'utm':
                from utm_setdown import remember
                remember(node, state.get('utm_setdown'))
            mark(node, action, placement=placement, support=surface)
            node.point_release_pending=False
            pending.unlink(missing_ok=True)
            state['specimen']={'scale_detach':'on_scale', 'table_detach':'on_table', 'detach':'on_' + final_support}[action]
        elif action in attachments:
            attachment = copy.deepcopy(attachments[action])
            if table and action == 'scale_attach':
                setdown.bind(attachment)
            node.pick_attach_object(attachment=attachment)
            mark(node, action)
            state['specimen']='held'
            if table and action == 'scale_attach':
                setdown.prepare(release_scenes['table_place'], attachment)
        elif action in contact_scenes:
            diff=contact_scenes[action]
            if not node.pick_service(node.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:
                raise RuntimeError(f'Could not update contact scene for {action}')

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
        if table:
            lease.callback(setdown.close)
        node.route_lease('claim')
        lease.callback(node.finish_route_lease)
        if direct and job.get('run_id'):
            from concurrent.futures import ThreadPoolExecutor
            from mtc_bed_place import plan_camera_return, next_view
            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='bed-view')
            lease.callback(pool.shutdown, wait=False, cancel_futures=True)
            camera_return = pool.submit(plan_camera_return, node, job['run_id'],
                                        release_scenes['place'], route['exit'])
        try:
            execute_weigh_steps(branch['stages'],move=move,gripper=gripper,scene_action=change,read_weight=read,continuous=continuous)
            job.update(held=False, home_reached=not job.get('at_next_view'), specimen_state=state['specimen'])
            if job.get('at_next_view'):
                set_phase(node, 'DONE', f'{node.side}: placed on bed and ready for the next D405 capture')
            elif direct:
                set_phase(node, 'DONE', f'{node.side}: placed on printer bed and returned home')
            else:
                mass = f'{job["weight_g"]:g} g' if job["weight_g"] is not None else 'weight unavailable'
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
