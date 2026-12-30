"""One-view pick on the existing MoveIt executor and motor owner; no CAN writer."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import copy,json,math,threading,time
from retained_target import TargetReceiver, fresh_target
from grasp_display_capture import save_display
import numpy as np
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.gripper_coordinates import model_finger_position
from types import SimpleNamespace
from rclpy.action import ActionClient
from rclpy.serialization import serialize_message, deserialize_message
from std_srvs.srv import SetBool
from std_msgs.msg import String
from control_msgs.action import FollowJointTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from moveit_msgs.action import ExecuteTrajectory
import moveit_motion
from moveit_msgs.srv import GetCartesianPath,ApplyPlanningScene,GetPlanningScene,GetPositionIK
from moveit_msgs.msg import CollisionObject,AttachedCollisionObject,PlanningScene,PlanningSceneComponents,AllowedCollisionEntry,RobotState,ObjectColor
from shape_msgs.msg import SolidPrimitive
from rebot_vr_mock.single_pick import run_single_pick, ClosureEvidence
from rebot_vr_mock.specimen_verification import VerificationStopped
from specimen_observation import verify
from rebot_vr_mock.grasp_search import look_at, observation_candidates, observation_center
from rebot_vr_mock.specimen_collision import fit_specimen_box

def arm(node):
    return getattr(node,'side','left')

def other_arm(node):
    return 'right' if arm(node)=='left' else 'left'

def platen_has_overhead_returns(node):
    top = node.specimen_world[2,3] + node.pick_object.primitives[0].dimensions[2]/2
    return any(lo[2] > top for lo, _ in getattr(node, 'platen_bounds', ()))

def pick_options(node):
    if getattr(node,'direct_platen_pick',False) is not True:
        for i,(g,target,pre,_) in enumerate(node.candidates):
            yield i,g,target,pre
        return
    from specimen_face_grasp import specimen_face_targets
    opened=min(model_finger_position(arm(node),v) for v in node.pick_open_fingers.values())
    # One entry face from the base side, one approach distance, both jaw rolls.
    box=node.specimen_world
    valid=[i for i,(g,_,_,_) in enumerate(node.candidates) if 0 < g[1] <= .08]
    if not valid:
        return
    face=max(range(4),key=lambda j: (1 if j<2 else -1)*(box[:2,j%2] @ box[:2,3]))
    # Keep both pads across the centre, without bringing the wrist as far
    # over the platen as a full-depth table grasp. Retain the deeper option.
    poses=((15,.014,.025),(15,.009,.025),(10,.014,.025),(15,.024,.025))
    if platen_has_overhead_returns(node):
        # A shallow entry can miss pregrasp IK while a steeper one blocks
        # the lift. Search the interval without changing bite or jaw height.
        poses=tuple((pitch,.009,.025) for pitch in (20,18,17,16,19)) + poses[:3]
    for contact in specimen_face_targets(box,node.pick_object.primitives[0].dimensions,node.region,
            opened,face_order=(face,),max_half_width=opened-.002,gap=.08,pick_poses=poses):
        target=contact['target']
        if not node.region.contains(target[:3,3]):
            continue
        i=max(valid,key=lambda j:node.candidates[j][1][:3,0] @ target[:3,0])
        for roll in (np.eye(4),np.diag([1.,-1.,-1.,1.])):
            yield i,node.candidates[i][0],target @ roll,contact['pregrasp'] @ roll

PLATEN_FINGER_TOLERANCE_M = .008


def platen_jaw_extent(node, tcp):
    """TCP X=0 is the fingertip plane. Only material behind it enters the jaws."""
    if getattr(node, 'fused', None) is not None:
        xyz, _, mask = node.fused
        local = (xyz[mask] - tcp[:3,3]) @ tcp[:3,:3]
        lateral = local[local[:,0] <= 0., 1]
        return np.max(np.abs(lateral)) if lateral.size else np.nan
    box = node.specimen_world
    dims = np.asarray(node.pick_object.primitives[0].dimensions)
    offset = abs(float(tcp[:3,1] @ (box[:3,3]-tcp[:3,3])))
    return offset + .5 * float(np.abs(tcp[:3,1] @ box[:3,:3]) @ dims)


def verify_platen_contact(node,target,actual,joints,*,closed):
    """Do not infer a held specimen from a stalled drive alone."""
    fingers=np.array([joints[arm(node)+'_gripper_joint'+str(j)] for j in (1,2)])
    box=node.specimen_world
    dims=np.asarray(node.pick_object.primitives[0].dimensions)
    expected=float(np.abs(target[:3,1] @ box[:3,:3]) @ dims)
    error=actual[:3,3]-target[:3,3]
    node.log('PLATEN_CONTACT_CHECK',closed=closed,delta_mm=(error*1000).tolist(),
             measured_mm=float(fingers.sum()*1000),expected_mm=expected*1000)
    # TCP delta is diagnostic. The trajectory executor already checks arrival.
    if (not np.isfinite(actual).all() or not np.isfinite(fingers).all()
            or not np.isfinite(error).all() or not np.isfinite(expected) or expected<=0):
        node.stop_unconfirmed_closure('insufficient','Invalid platen grasp measurement')
    if not closed and not platen_jaw_extent(node, actual) < fingers.min():
        node.stop_unconfirmed_closure('insufficient','Specimen falls outside open jaw width')
    # Same 8 mm per-side observation tolerance used by verify_wrist_target.
    if closed and abs(float(fingers.sum())-expected)>2*PLATEN_FINGER_TOLERANCE_M:
        node.stop_unconfirmed_closure('insufficient','Grip width inconsistent with observed specimen')


def plan_platen_home(node, request, scene):
    """Plan only, in the same MTC world as the loaded lift and withdrawal."""
    from graspnet_mtc_pick import plan_segments
    # Physical MoveGroup replaces request.start_state with the *current* HOLD.
    # The private MTC FixedState must instead retain the future exit state.
    future = copy.copy(scene)
    future.robot_state = copy_robot_state(request.start_state)
    if future.is_diff or future.robot_state.is_diff:
        raise RuntimeError('Platen HOME needs a full planning scene')
    _, (home,) = plan_segments(node, 'held_home', scene_override=future)
    return home


def check_platen_return(node, contact, target, lift):
    """Screen the loaded path on a private scene. No attachment or motion commands."""
    import home_motion
    from graspnet_mtc_pick import plan_segments
    from mtc_transfer import native_support
    from rebot_vr_mock.grasp_geometry import fk

    node.pick_check()
    node.require_current_surface()
    source = node.route_scene()
    specimen = node.pick_object.id
    objects = source.world.collision_objects
    if sum(o.id == specimen for o in objects) != 1 or payload_attachments(source.robot_state):
        raise RuntimeError('Need one unheld specimen in the platen scene')
    start = copy_robot_state(contact)
    start.is_diff = False
    joints = start.joint_state
    q = dict(zip(joints.name, joints.position))
    tcp = fk(node.model, q)[arm(node) + '_tcp']
    if not np.isfinite(tcp).all() or np.linalg.norm(tcp[:3, 3] - target[:3, 3]) > .005:
        raise RuntimeError('Planned platen contact differs from the requested target')
    box = node.specimen_world
    dims = np.asarray(node.pick_object.primitives[0].dimensions)
    half_width = float(np.abs(tcp[:3, 1] @ box[:3, :3]) @ dims) / 2
    offset = abs(float(tcp[:3, 1] @ (box[:3, 3] - tcp[:3, 3])))
    for i in (1, 2):
        name = f'{arm(node)}_gripper_joint{i}'
        if not 0 < half_width or not half_width + offset < q.get(name, 0.):
            raise RuntimeError('Planned specimen does not fit the measured jaw opening')
        joints.position[joints.name.index(name)] = half_width

    # Transfer the specimen once: world + attached copies would self-collide.
    scene = copy.copy(source)
    scene.world = copy.copy(source.world)
    scene.world.collision_objects = [o for o in objects if o.id != specimen]
    start.attached_collision_objects = list(source.robot_state.attached_collision_objects)
    replace_payload(start, [node.place_attachment(tcp)])
    scene.robot_state = start

    # Clear overhead returns horizontally before folding the arm. Plan from
    # the loaded lift endpoint, keeping all obstacles in the private scene.
    request = home_motion.home_request(arm(node))
    request.start_state = node.pick_end_state(start, lift)
    paths = [lift]
    if platen_has_overhead_returns(node):
        joints = request.start_state.joint_state
        raised = dict(zip(joints.name, joints.position))
        exit_pose = fk(node.model, raised)[arm(node) + '_tcp'].copy()
        base = -np.array([node.region.x, node.region.y])
        if np.linalg.norm(base) <= .11:
            raise RuntimeError('No room for platen withdrawal toward base')
        exit_pose[:2,3] += .11 * base / np.linalg.norm(base)
        node.pick_check()
        withdrawal = node.pick_cartesian(request.start_state, exit_pose)
        check_platen_path(withdrawal, start=raised)
        paths.append(withdrawal)
        request.start_state = node.pick_end_state(request.start_state, withdrawal)
    home = plan_platen_home(node, request, scene)
    end = request.start_state.joint_state
    check_platen_path(home, start=dict(zip(end.name, end.position)), goal=request.goal_constraints[0],
                      start_tolerance=1e-5)
    check_platen_path(lift, start=q)
    node.pick_check()
    paths.append(home)
    plan_segments(node, 'validate_transfer', scene_override=scene,
                  held_paths=paths, source_support=native_support(node.region))
    node.pick_check()
    node.log('PLATEN_RETURN_CHECKED', width_mm=half_width * 2000.,
             lift_points=len(lift.joint_trajectory.points), home_points=len(home.joint_trajectory.points),
             withdrawal_points=len(paths[1].joint_trajectory.points) if len(paths)==3 else 0)
    return tuple(paths)


def check_platen_path(trajectory, *, start=None, goal=None, start_tolerance=.015):
    """Match the native transfer start tolerance and the requested HOME bounds."""
    path = trajectory.joint_trajectory
    names = path.joint_names
    if (len(names) != 6 or set(names) != {f'left_joint{i}' for i in range(1, 7)}
            or len(path.points) < 2 or trajectory.multi_dof_joint_trajectory.points
            or any(len(p.positions) != 6 or not all(map(math.isfinite, p.positions))
                   for p in path.points)):
        raise RuntimeError('Invalid left platen trajectory')
    if start is not None and any(not abs(start.get(n, math.nan) - v) <= start_tolerance
                                 for n, v in zip(names, path.points[0].positions)):
        raise RuntimeError('Platen trajectory start differs from arm position')
    if goal is not None:
        end = dict(zip(names, path.points[-1].positions))
        for c in goal.joint_constraints:
            if not -c.tolerance_below <= end[c.joint_name] - c.position <= c.tolerance_above:
                raise RuntimeError('Platen return endpoint is not HOME')


def run_platen_segment(node, paths, *, lifting=False):
    """Revalidate this pick's paths against actual attachment and current scene."""
    from graspnet_mtc_pick import plan_segments
    from mtc_transfer import native_support

    def check_payload():
        node.require_current_surface()
        state = node.pick_live_start(read_robot_state(node))
        held = [(a.object.id, a.link_name) for a in payload_attachments(state)]
        if arm(node) != 'left' or held != [(node.pick_object.id, 'left_tcp')]:
            raise RuntimeError('Platen specimen attachment changed')
        return state

    def check_start(path):
        if node.stop_event.is_set():
            raise RuntimeError('Canceled; platen motion not started')
        state = check_payload()
        joints = state.joint_state
        check_platen_path(path, start=dict(zip(joints.name, joints.position)))
        _, actual = node.pick_check()
        check_platen_path(path, start=actual)

    if lifting:
        check_start(paths[0])
        plan_segments(node, 'validate_transfer', held_paths=list(paths),
                      source_support=native_support(node.region))
        check_start(paths[0])
        node.pick_run_trajectory(paths[0], for_capture=True)
        return
    # Only after lift verification. No platen contact permitted on return.
    for path in paths:
        check_start(path)
        plan_segments(node, 'validate_lift', trajectory_to_check=path)
        check_start(path)
        node.pick_run_trajectory(path)
        check_payload()
    _, actual = node.pick_check()
    if not all(abs(actual.get(n, math.nan)) <= math.radians(3)
               for n in paths[-1].joint_trajectory.joint_names):
        raise RuntimeError('Measured left arm did not reach HOME within 3 degrees')


def platen_box_pose(box):
    """Round the resting box toward free space for the world/TCP round trip."""
    from grasp_search import pose
    result=pose(box)
    # At metre scale, accumulated transform roundoff can put a resting box
    # ~1e-16 m inside a coplanar mesh. Keep its full extents and grasp target.
    result.position.z+=64*math.ulp(1.)
    return result


def platen_obstacle_bounds(cluster, floor, specimen_top, frame):
    """Extend an unassociated return to the platen unless rays show a gap.

    Preserve the measured cluster and a guard band. Only carve contiguous
    fully observed slices; never infer space beyond an occluded slice.
    """
    lo,hi=cluster.min(0)-.001,cluster.max(0)+.001
    bottom=lo[2]-.005
    lo[2]=floor
    if frame is None or bottom <= specimen_top+.006:
        return lo,hi
    transform=frame['world_camera']
    eye=transform[:3,3]
    if eye[2] <= hi[2]:
        return lo,hi
    rays=frame['xyz'] @ transform[:3,:3].T
    points=rays+eye
    inside=np.all((points[:,:2]>=lo[:2]) & (points[:,:2]<=hi[:2]),axis=1)
    if np.any(inside & (points[:,2]>specimen_top) & (points[:,2]<bottom)):
        return lo,hi
    # Intersect depth rays with horizontal slices, checking the entire
    # footprint rather than treating one distant pixel as a free column.
    down=rays[:,2]<-.001
    slopes=rays[down,:2]/rays[down,2:]
    depths=points[down,2]
    width=hi[:2]-lo[:2]
    bins=np.ceil(width/.002).astype(int)
    verified=floor
    for z in np.arange(specimen_top+.003,bottom,.002):
        xy=(eye[:2]-lo[:2])+slopes*(z-eye[2])
        hit=(xy[:,0]>=0)&(xy[:,0]<width[0])&(xy[:,1]>=0)&(xy[:,1]<width[1])
        if not hit.any() or np.any(depths[hit]>=z-.002):
            lo[2]=verified
            return lo,hi
        cells=(xy[hit]*(bins/width)).astype(int)
        if len(np.unique(cells[:,0]*bins[1]+cells[:,1])) != bins.prod():
            lo[2]=verified
            return lo,hi
        verified=z-.002
    lo[2]=bottom
    return lo,hi


def platen_obstacle_boxes(cluster, lo, hi, frame, *, floor):
    """Refine only a fully observed gap beneath an elevated sloping return."""
    bins = np.ceil((hi[:2]-lo[:2])/.002).astype(int)
    # Leave partially observed gaps and large or sparse obstacles unchanged.
    if (frame is None or lo[2] <= floor or lo[2] < cluster[:, 2].min()-.006-1e-10 or
            bins.prod() > 128 or len(cluster) < 45):
        return [(lo, hi)]
    step = (hi[:2]-lo[:2])/bins
    cells = np.indices(tuple(bins)).reshape(2, -1).T
    lower = lo[:2]+cells*step
    upper = lo[:2]+(cells+1)*step
    # Guard each return by 1 mm, plus 5 mm below, in every touched column.
    cap = np.full(len(cells), hi[2]-.001)
    for i, (a, b) in enumerate(zip(lower, upper)):
        near = np.all((cluster[:, :2] >= a-.001) & (cluster[:, :2] <= b+.001), axis=1)
        if near.any():
            cap[i] = cluster[near, 2].min()-.006
    transform = frame['world_camera']
    eye = transform[:3, 3]
    rays = frame['xyz'] @ transform[:3, :3].T
    rays = rays[rays[:, 2] < -.001]
    slopes = rays[:, :2]/rays[:, 2:]
    depths = eye[2]+rays[:, 2]
    bottom = np.full(len(cells), lo[2])
    active = cap > lo[2]
    # Continue from the confirmed gap. Missing or occluded rays permanently
    # stop the corresponding column. Never infer free space above an occlusion.
    for z in np.arange(lo[2]+.002, hi[2], .001):
        if not active.any():
            break
        xy = (eye[:2]-lo[:2])+slopes*(z-eye[2])
        hit = np.all((xy >= 0.) & (xy < hi[:2]-lo[:2]), axis=1)
        indices = np.minimum((xy[hit]/step).astype(int), bins-1)
        ids = indices[:, 0]*bins[1]+indices[:, 1]
        clear = np.zeros(len(cells), dtype=bool)
        clear[ids] = True
        clear[ids[depths[hit] >= z-.002]] = False
        active &= clear
        bottom[active] = np.minimum(cap[active], z-.002)
        active &= bottom < cap
    if not np.any(bottom > lo[2]):
        return [(lo, hi)]
    return [(np.r_[a, z], np.r_[b, hi[2]]) for a, b, z in zip(lower, upper, bottom)]


def platen_lift_clear(box,dims,obstacles,*,rise=.05):
    """Require a separating axis for each obstacle over the whole vertical lift."""
    # Project both boxes onto world and specimen axes. For yawed specimens
    # this also tests the empty corners of the world-aligned bounding box.
    # Missing separation is always a rejection; MoveIt still checks the path.
    rotation = box[:3,:3]
    axes = np.vstack((np.eye(3), rotation.T))
    half_lift = np.array([0., 0., rise/2])
    center = box[:3,3] + half_lift
    radius = np.abs(axes @ rotation) @ (np.asarray(dims)/2) + np.abs(axes @ half_lift)
    for lo, hi in obstacles:
        lo, hi = np.asarray(lo), np.asarray(hi)
        distance = np.abs(axes @ ((lo+hi)/2 - center))
        extent = radius + np.abs(axes) @ ((hi-lo)/2)
        if not np.any(distance > extent + 1e-9):
            return False
    return True


def platen_view(region):
    """Keep the wrist towards the base instead of reaching over the platen."""
    center = observation_center(region)
    reach = np.linalg.norm(center[:2])
    # One platen diameter plus 40 mm toward the base, independent of the search ROI.
    standoff = region.size + .040
    if reach <= standoff or region.ceiling is None:
        raise RuntimeError('UTM observation requires a registered platen and clearance')
    eye = center.copy()
    eye[:2] -= standoff * center[:2] / reach
    eye[2] += .22
    if not region.ray_clear(center, eye):
        raise RuntimeError('Upper platen obstructs the wrist view')
    camera = look_at(eye, center)
    camera[:3, :2] *= -1  # half turn about the optical axis for the left wrist
    return camera

def read_robot_state(node):
    """Read joints and attachments without transferring the world collision mesh."""
    request = GetPlanningScene.Request()
    request.components.components = (PlanningSceneComponents.ROBOT_STATE |
                                     PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS)
    return node.pick_service(node.pick_scene, request).scene.robot_state

def copy_robot_state(state):
    """Isolate every state field using ROS serialization, not Python vertex walks."""
    return deserialize_message(serialize_message(state), RobotState)

class PickMixin:
    def init_pick(self,group):
        self.specimen_model=None
        self.pick_cad_object=None;self.held_cad=None
        self.pick_cart=self.create_client(GetCartesianPath,'/compute_cartesian_path',callback_group=group)
        self.pick_ik=self.create_client(GetPositionIK,'/compute_ik',callback_group=group)
        self.pick_apply=self.create_client(ApplyPlanningScene,'/apply_planning_scene',callback_group=group)
        self.pick_scene=self.create_client(GetPlanningScene,'/get_planning_scene',callback_group=group)
        self._scene_fallback_lock = threading.Lock()
        self.pick_execute=ActionClient(self,ExecuteTrajectory,'/execute_trajectory',callback_group=group)
        self.pick_fingers={side:self.create_client(SetBool,'/hardware/planning_gripper/'+side,callback_group=group) for side in ('left','right')}
        self.pick_gripper_models={side:ActionClient(self,FollowJointTrajectory,'/'+side+'_gripper_controller/follow_joint_trajectory',callback_group=group) for side in ('left','right')}
        self.pick_finger=self.pick_fingers[arm(self)]
        self.pick_gripper_model=self.pick_gripper_models[arm(self)]
        self.pick_held=None
        self.pick_target_changed=threading.Event()
        self.target_receiver=TargetReceiver(self.context,self.on_pick_held)
        self.pick_contact=0.
        self.create_subscription(String,'/hardware/gripper_contact',self.on_pick_contact,10,callback_group=group)
    def on_pick_held(self,msg):
        age=self.get_clock().now().nanoseconds/1e9-(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9)
        if 0<=age<=.25 and len(msg.name)==len(msg.position) and len(set(msg.name))==len(msg.name):
            sampled=time.monotonic()-age
            if self.pick_held is None or sampled>self.pick_held[0]:
                self.pick_held=(sampled,dict(zip(msg.name,msg.position)))
                self.pick_target_changed.set()
    def on_pick_contact(self,msg):
        try:
            data=json.loads(msg.data)
            if data.get('side')==arm(self) and data.get('type')=='gripper_contact':
                stamp=float(data['stamp'])
                if 0<=time.monotonic()-stamp<=.2:self.pick_contact=stamp
        except (ValueError,TypeError,KeyError):pass
    def pick_service(self,client,request):
        if not client.wait_for_service(timeout_sec=2.):raise RuntimeError('Pick service unavailable: '+client.srv_name)
        started=time.monotonic()
        # Recover a dropped scene reply within the original 15 s budget.
        # Commands and scene mutations are strictly single-shot.
        read_scene = client is getattr(self, 'pick_scene', None) and isinstance(request, GetPlanningScene.Request)
        # After a dropped reply burst, reach the working reader earlier.
        # Keep both probes and the full budget if the resident planner is busy.
        deadlines = (15.,)
        if read_scene:
            recovering = started < getattr(self, '_scene_read_recovery_until', 0.)
            deadlines = (.3, .7, 15.) if recovering else (1., 3., 15.)
        for deadline in deadlines:
            if read_scene and deadline == 15.:
                # The shared Python client missed two replies. Use a fresh
                # snapshot from the resident MoveIt reader, never saved state.
                planner = getattr(self, 'pick_planner', None)
                if callable(getattr(planner, 'scene', None)):
                    try:
                        # The collision snapshot and the attachment check can
                        # time out together. Queue only behind another fallback
                        # read. A planner solving a route still returns None.
                        gate = getattr(self, '_scene_fallback_lock', None)
                        acquired = gate is None
                        while not acquired and time.monotonic() < started + deadline - 1.:
                            if self.stop_event.is_set():
                                raise RuntimeError('Canceled')
                            acquired = gate.acquire(timeout=.05)
                        fresh = None
                        if acquired:
                            try:
                                if self.stop_event.is_set():
                                    raise RuntimeError('Canceled')
                                fresh = planner.scene(self.stop_event.is_set, idle_only=True)
                            finally:
                                if gate is not None:
                                    gate.release()
                    except RuntimeError as exc:
                        if self.stop_event.is_set():
                            raise
                        self.log('ROS_SCENE_NATIVE_UNAVAILABLE', reason=str(exc))
                    else:
                        if fresh is not None:
                            self._scene_read_recovery_until = time.monotonic() + 60.
                            self.log('ROS_SCENE_NATIVE_RECOVERED', components=request.components.components,
                                     seconds=time.monotonic()-started)
                            return GetPlanningScene.Response(scene=fresh)
            future=client.call_async(request)
            try:
                response=self.await_future(future, max(0., started+deadline-time.monotonic()))
                if read_scene:
                    self._scene_read_recovery_until = 0.
                return response
            except Exception as exc:
                elapsed=time.monotonic()-started
                if str(exc)=='ROS request timed out' and deadline<15 and elapsed<15:
                    self.log('ROS_SCENE_READ_RETRY',service=client.srv_name,seconds=elapsed,
                             components=request.components.components)
                    continue
                self.log('ROS_SERVICE_FAILED',service=client.srv_name,seconds=elapsed,reason=str(exc))
                raise RuntimeError(f'{client.srv_name}: {exc}') from exc
            finally:
                if not future.done():
                    client.remove_pending_request(future);future.cancel()
    def pick_check(self):
        if self.stop_event.is_set():raise RuntimeError('Canceled')
        s,q=self.state()
        if s.get('fault') or s.get('hold_requested') or not s.get('enabled') or not s.get('gravity_ready'):raise RuntimeError('Pick motor owner not ready')
        if any(abs(q[k]-v)>.02 for k,v in self.pick_right.items()):raise RuntimeError('Other arm moved during pick')
        return s,q
    def pick_object_points(self):
        if getattr(getattr(self,'a',None),'grasp_backend',None)=='yolo_foundationpose':
            if getattr(self,'specimen_model',None) is None:raise RuntimeError('Fresh accepted FoundationPose geometry required')
            return np.array(self.specimen_model['corners_world'])
        xyz,_,mask=self.fused
        return xyz[mask]

    def pick_world_object(self, *, apply=True, measured_fingers_only=False, specimen_geometry=None, cad_geometry=None):
        from grasp_search import pose
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ALLOWED_COLLISION_MATRIX|PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        direct=getattr(self,'direct_platen_pick',False) is True
        if direct:
            req.components.components |= PlanningSceneComponents.WORLD_OBJECT_NAMES
        old=self.pick_service(self.pick_scene,req).scene
        if payload_attachments(old.robot_state):raise RuntimeError('An object is already attached; resolve it before another pick')
        if cad_geometry is None and not measured_fingers_only and getattr(getattr(self,'a',None),'grasp_backend',None)=='yolo_foundationpose':
            cad_geometry = getattr(self, 'specimen_model', None)
            if cad_geometry is None:raise RuntimeError('Fresh accepted FoundationPose geometry required')
        if cad_geometry is not None:
            t=np.array(cad_geometry['box_world']);dimensions=np.array(cad_geometry['dimensions_m'])
        else:
            if measured_fingers_only:
                xyz,_,mask=self.fused
                points=xyz[mask]
            else:
                points=PickMixin.pick_object_points(self)
            if len(points)<45:raise RuntimeError('Not enough target points for collision object')
            t,dimensions=fit_specimen_box(points,remove_sparse=measured_fingers_only)
            if (direct or
                    (getattr(self, 'run_dir', None) is not None and (self.run_dir/'overhead/metadata.json').is_file())):
                # Overhead and raised wrist observations both miss lower sidewalls.
                top = t[2,3] + dimensions[2]/2
                dimensions[2] = top - self.region.z
                t[2,3] = self.region.z + dimensions[2]/2
        if specimen_geometry is not None:
            t,dimensions=specimen_geometry(t,dimensions,self.region.z)
        obj=CollisionObject();obj.id='grasp_search_specimen';obj.header.frame_id='world'
        obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=dimensions.tolist())]
        obj.primitive_poses=[platen_box_pose(t) if direct and measured_fingers_only else pose(t)]
        obj.operation=CollisionObject.ADD
        self.specimen_world=t
        self.log('SPECIMEN_COLLISION',dimensions_m=dimensions.tolist(),world_box=t.tolist(),margin_m=getattr(self,'specimen_model',{}).get('margin_m',.001) if getattr(self,'specimen_model',None) else .001)
        self.pick_object=obj
        save_display(self)
        acm=old.allowed_collision_matrix
        names=['grasp_search_specimen']+contact_names(('left','right'))
        permitted=contact_names((arm(self),),fingers_only=measured_fingers_only)
        for name in names:
            if name not in acm.entry_names:
                acm.entry_names.append(name)
                for row in acm.entry_values:row.enabled.append(False)
                acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
        i=acm.entry_names.index(names[0])
        for name in names[1:]:
            j=acm.entry_names.index(name);allowed=name in permitted
            acm.entry_values[i].enabled[j]=allowed;acm.entry_values[j].enabled[i]=allowed
        scene=PlanningScene(is_diff=True);scene.world.collision_objects=[obj];scene.allowed_collision_matrix=acm
        if direct:
            # Unassociated returns are not part of the payload. Keep them
            # fixed in the scene, with no finger-contact permission.
            obstacle=CollisionObject(id='utm_platen_other_returns')
            obstacle.header.frame_id='world'
            frames=getattr(self,'capture_frames',())
            frame=frames[0] if len(frames)==1 else None
            self.platen_bounds=[]
            for cluster in getattr(self,'platen_obstacles',()):
                lo,hi=platen_obstacle_bounds(cluster,self.region.z,t[2,3]+dimensions[2]/2,frame)
                self.platen_bounds.append((lo,hi))
                boxes=platen_obstacle_boxes(cluster,lo,hi,frame,floor=self.region.z)
                self.log('PLATEN_OBSTACLE',points=len(cluster),lo=lo.tolist(),hi=hi.tolist(),boxes=len(boxes))
                for lower,upper in boxes:
                    obstacle.primitives.append(SolidPrimitive(type=SolidPrimitive.BOX,dimensions=(upper-lower).tolist()))
                    center=np.eye(4)
                    center[:3,3]=(lower+upper)/2
                    obstacle.primitive_poses.append(pose(center))
            # MoveIt rejects the scene diff if REMOVE names an absent object.
            if obstacle.primitives or any(o.id == obstacle.id for o in old.world.collision_objects):
                obstacle.operation=CollisionObject.ADD if obstacle.primitives else CollisionObject.REMOVE
                scene.world.collision_objects.append(obstacle)
        color=ObjectColor(id=obj.id);color.color.r=.7;color.color.g=.2;color.color.b=.8;color.color.a=.06;scene.object_colors=[color]
        if not apply:
            return scene
        if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=scene)).success:raise RuntimeError('Cannot apply specimen collision object')
        # Bind the CAD axes to this installed object, not the latest inference.
        self.pick_cad_object=copy.deepcopy(obj) if cad_geometry is not None else None
    def _contact_ik_request(self,goal,state):
        from scan_motion import pose
        req=GetPositionIK.Request();ik=req.ik_request
        ik.group_name=arm(self)+'_arm';ik.ik_link_name=arm(self)+'_tcp'
        ik.robot_state=state;ik.pose_stamped.header.frame_id='world';ik.pose_stamped.pose=pose(goal)
        ik.avoid_collisions=True;ik.timeout.nanosec=200000000
        return req

    def pick_candidate_batch(self, targets, joints):
        """Pipeline read-only compute_ik calls with the same captured seed."""
        client = self.pick_ik
        if not client.wait_for_service(timeout_sec=2.):
            raise RuntimeError('Pick service unavailable: '+client.srv_name)
        state = RobotState()
        state.joint_state.name = list(joints)
        state.joint_state.position = list(joints.values())
        pending = []
        try:
            for target in targets:
                if self.stop_event.is_set():
                    raise InterruptedError('MTC planning canceled')
                request = PickMixin._contact_ik_request(self, target, state)
                pending.append(client.call_async(request))
            results = []
            for future in pending:
                if self.stop_event.is_set():
                    raise InterruptedError('MTC planning canceled')
                results.append(self.await_future(future, 15).error_code.val == 1)
            return results
        finally:
            for future in pending:
                if not future.done():
                    client.remove_pending_request(future)
                    future.cancel()

    def pick_candidate_reachable(self,target,pre,joints=None):
        return PickMixin.pick_pregrasp_state(self,target,pre,joints) is not None

    def pick_pregrasp_state(self,target,pre,joints=None):
        """Cheap exact IK screen before expensive OMPL trials of YOLO poses."""
        if joints is None:_,q=self.pick_check()
        else:q=joints  # Explicit snapshot for the read-only RViz preview.
        state=RobotState();state.joint_state.name=list(q);state.joint_state.position=list(q.values())
        # Printer screening passes the same contact as both endpoints. A
        # successful collision-aware solve already answers that exact query.
        goals = (target,) if joints is not None and np.array_equal(target,pre) else (target,pre)
        for goal in goals:
            if joints is None:self.pick_check()
            req=PickMixin._contact_ik_request(self,goal,state)
            result=self.pick_service(self.pick_ik,req)
            if result.error_code.val!=1:return None
            state=result.solution
        return state

    def pick_cartesian(self,start,target,*,scaling=(.1,.1),max_step=.005,compact=False):
        from moveit_motion import pose
        req=GetCartesianPath.Request();req.header.frame_id='world';req.start_state=start
        req.group_name=arm(self)+'_arm';req.link_name=arm(self)+'_tcp';req.waypoints=[pose(target)]
        req.max_step=max_step;req.jump_threshold=1.5;req.avoid_collisions=True
        if hasattr(req,'max_velocity_scaling_factor'):
            req.max_velocity_scaling_factor,req.max_acceleration_scaling_factor=scaling
        planner = getattr(self, 'pick_planner', None)
        if compact and getattr(planner, 'compact_cartesian', False) is True:
            r = planner.cartesian(req, self.stop_event.is_set)
        else:
            r = self.pick_service(self.pick_cart,req)
        if r.error_code.val!=1 or not .999 <= r.fraction <= 1. or len(r.solution.joint_trajectory.points)<2:
            raise RuntimeError(f'Cartesian approach/lift incomplete or colliding ({r.fraction:.1%}, code {r.error_code.val})')
        # Some MoveIt versions do not time-parametrize the Cartesian service.
        times=[p.time_from_start.sec+p.time_from_start.nanosec/1e9 for p in r.solution.joint_trajectory.points]
        if times[-1]<=0 or any(b<=a for a,b in zip(times,times[1:])):raise RuntimeError('Cartesian trajectory has no valid timing')
        return r.solution
    @staticmethod
    def pick_end_state(start,trajectory):
        state=copy_robot_state(start);j=state.joint_state
        values=dict(zip(j.name,j.position));values.update(zip(trajectory.joint_trajectory.joint_names,trajectory.joint_trajectory.points[-1].positions))
        j.name=list(values);j.position=list(values.values());j.velocity=[];j.effort=[];state.is_diff=False
        return state
    def pick_run_trajectory(self,trajectory,*,check=None,settle=True,for_capture=False):
        check=check or self.pick_check
        check()
        moveit_motion.execute_trajectory(self,trajectory,self.pick_right,check=check)
        if settle:
            # The next operation, not the task/phase name, determines the dwell.
            wait = self.settle if for_capture else getattr(self, 'settle_handoff', self.settle)
            wait(self.pick_right)
        return check()
    def sync_pick_gripper(self):
        # Only the virtual finger geometry is updated; existing owner remains the
        # sole CAN writer and its planning gripper target remains unchanged.
        _,q=self.pick_check()
        side=arm(self)
        names=[side+'_gripper_joint1',side+'_gripper_joint2']
        if not self.pick_gripper_model.wait_for_server(timeout_sec=2.):raise RuntimeError('Gripper collision model controller unavailable')
        goal=FollowJointTrajectory.Goal();goal.trajectory.joint_names=names
        # Signed encoder noise remains in measured feedback. Keep the virtual
        # model within its rail limits so a gripper state cannot veto arm output.
        positions=[model_finger_position(side,q[n]) for n in names]
        # The real gripper has already arrived/contacted. Two 100 Hz sampler
        # ticks synchronize its virtual geometry; still await the action ACK.
        goal.trajectory.points=[JointTrajectoryPoint(positions=positions,time_from_start=Duration(nanosec=20000000))]
        handle=self.await_future(self.pick_gripper_model.send_goal_async(goal),3)
        if not handle.accepted:raise RuntimeError('Gripper collision geometry sync rejected')
        result=self.await_future(handle.get_result_async(),4)
        if result.status!=4 or result.result.error_code!=0:raise RuntimeError('Gripper collision geometry sync failed')
    def pick_live_start(self,state):
        _,q=self.pick_check()
        snapshot=fresh_target(self)
        if snapshot is None:raise RuntimeError('No fresh retained motor target for Cartesian start')
        held=snapshot[1]
        for i,n in enumerate(state.joint_state.name):
            if n.startswith(arm(self)+'_gripper_joint'):state.joint_state.position[i]=q[n]
            elif n.startswith(('left_joint','right_joint')):state.joint_state.position[i]=held[n]
        state.is_diff=False
        return state
    def pick_gripper(self,opening):
        self.pick_check();sent=time.monotonic();sent_wall=time.time();evidence=ClosureEvidence()
        result=self.pick_service(self.pick_finger,SetBool.Request(data=opening))
        if not result.success:raise RuntimeError(result.message)
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            s,q=self.pick_check();raw=s['raw'][arm(self)][6]
            if s['timestamp']<=sent_wall:
                time.sleep(.03);continue
            if opening and raw>=open_position(arm(self))-math.radians(5):
                self.sync_pick_gripper();return True
            if not opening and raw<.10:
                self.stop_unconfirmed_closure('failure','Measured empty closure')
            if not opening and self.pick_contact>sent:
                self.log('PICK_CONTACT_ESTIMATE',raw=raw);self.sync_pick_gripper();return True
            if not opening and s['timestamp']>sent_wall and evidence.update(raw,s['timestamp']):
                self.log('PICK_CONTACT_ESTIMATE',raw=raw,source='stable_nonempty_closing_obstruction')
                self.sync_pick_gripper();return True
            time.sleep(.03)
        if opening:raise RuntimeError('Gripper did not reach open position')
        self.stop_unconfirmed_closure('insufficient','No fresh, stable gripper contact estimate')

    def stop_unconfirmed_closure(self,outcome,reason):
        self.verification=dict(schema='rebot.specimen_verification.v1',run_id=self.run_dir.name,
                               stage='close',side=arm(self),outcome=outcome,reason=reason,action='stop')
        self.log('SPECIMEN_VERIFICATION',**self.verification)
        raise VerificationStopped(reason+'; lift not executed')

    def resume_pick_lift(self):
        from rebot_vr_mock.grasp_geometry import fk
        s,q=self.state(True)
        self.pick_right={k:v for k,v in q.items() if k.startswith(other_arm(self)+'_')}
        if s['raw'][arm(self)][6]<=.15:raise RuntimeError('Gripper is closed/empty; no lift')
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE|PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        state=self.pick_service(self.pick_scene,req).scene.robot_state
        attached=payload_attachments(state)
        if len(attached)!=1 or attached[0].object.id!='grasp_search_specimen' or attached[0].link_name!=arm(self)+'_tcp':
            raise RuntimeError('Expected one specimen attached to selected TCP; no lift')
        before=fk(self.model,q)[arm(self)+'_tcp']
        from grasp_place import matrix
        obj=attached[0].object
        source=before@matrix(obj.pose)@matrix(obj.primitive_poses[0])
        baseline=verify(self,'before_lift',arm(self),source,obj.primitives[0].dimensions,
                        tcp_before=before,cad=self.held_cad is not None)
        source[:3,3]=baseline.center
        state=self.pick_service(self.pick_scene,req).scene.robot_state
        if payload_attachments(state)!=attached:
            raise VerificationStopped('Specimen attachment changed during pre-lift observation')
        target=before.copy();target[2,3]+=.05
        self.phase='PICK_LIFT';self.detail='Resume collision-checked 5cm lift'
        start=self.pick_live_start(state)
        self.pick_run_trajectory(self.pick_cartesian(start,target), for_capture=True)
        self.verify_lift(before,source,obj.primitives[0].dimensions)
        self.phase='PICK_DONE';self.detail='Observed lifted specimen; gripper remains holding.'

    def verify_lift(self,before,source,dimensions):
        from rebot_vr_mock.grasp_geometry import fk
        _,q=self.pick_check()
        expected=fk(self.model,q)[arm(self)+'_tcp']@np.linalg.inv(before)@source
        verify(self,'pick',arm(self),expected,dimensions,tcp_before=before,start_z=source[2,3],
               cad=self.held_cad is not None)

    def pick_attach_object(self, *, attachment=None):
        from rebot_vr_mock.grasp_geometry import fk
        if attachment is None:
            req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE
            state=self.pick_live_start(self.pick_service(self.pick_scene,req).scene.robot_state)
            q=dict(zip(state.joint_state.name,state.joint_state.position))
            # Bind to the same retained target used by the next motion plan.
            attachment=self.place_attachment(fk(self.model,q)[arm(self)+'_tcp'])
        attached=attachment
        scene=PlanningScene(is_diff=True);scene.robot_state.is_diff=True
        scene.robot_state.attached_collision_objects=[attached]
        if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=scene)).success:
            raise RuntimeError('Could not attach held object')
        # Relink the overlay immediately, before sending the lift trajectory.
        self.specimen_generation += 1
        self.scene_has_payload = True
        self.update_attached_visual(attached.object, attached.link_name)
        self.draw_specimen_marker(attached.object, attached.link_name)
        self.publish()
        from grasp_place import matrix
        self.held_cad=None
        if self.pick_object==getattr(self,'pick_cad_object',None):
            self.held_cad=dict(attachment=copy.deepcopy(attached),
                reference=matrix(self.pick_object.pose)@matrix(self.pick_object.primitive_poses[0]))
        if hasattr(self,'save_held_cad'):self.save_held_cad()

    def pick_open_state(self,state):
        state=copy_robot_state(state)
        for i,name in enumerate(state.joint_state.name):
            if name.startswith(arm(self)+'_gripper_joint'):
                state.joint_state.position[i]=self.pick_open_fingers[name]
        return state

    def check_pick_surface_scene(self):
        if self.region.surface in (None, 'table'):
            return
        from grasp_support_scene import validate_support_scene
        # Use the resident planner's live snapshot. Only unchanged mesh
        # buffers are reused; poses, attachments and IDs are always current.
        planner = getattr(self, 'pick_planner', None)
        if planner is not None and planner.status().get('ready'):
            scene = self.route_scene()
        else:
            req = GetPlanningScene.Request()
            req.components.components = PlanningSceneComponents.WORLD_OBJECT_GEOMETRY
            scene = self.pick_service(self.pick_scene, req).scene
        validate_support_scene(scene, self.region)

    def assert_scan_empty(self):
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        self.scene_has_payload = bool(payload_attachments(self.pick_service(self.pick_scene,req).scene.robot_state))
        if self.scene_has_payload:
            raise RuntimeError('A specimen is already attached; complete Place before another scan/pick')

    def single_pick(self,plan_only=False,place=False,scan_only=False):
        self.direct_platen_pick = (
            not place and not scan_only and getattr(self, 'side', None) == 'left'
            and getattr(getattr(self, 'region', None), 'surface', None) == 'utm_platen'
            and getattr(self.a, 'grasp_backend', 'graspnet') == 'graspnet'
        )
        try:
            options=dict(plan_only=plan_only,place=place)
            if scan_only:options['scan_only']=True
            checked_home = self._single_pick(**options)
        except VerificationStopped:
            raise  # Keep the current settled pose until the specimen is reconciled.
        except Exception as exc:
            # A close may have succeeded even if its acknowledgement, scene
            # attachment or subsequent observation failed. Do not plan empty.
            if plan_only or (self.direct_platen_pick and getattr(self, 'phase', None)
                             in ('PICK_APPROACH', 'PICK_LIFT', 'PICK_VERIFY')):
                raise
            # A completed failed segment may return home; Stop, live motion,
            # stale feedback and motor faults are rejected by return_scan_home.
            # Keep any attached specimen and the existing gripper HOLD intact.
            try:
                self.return_scan_home()
            except Exception as home_error:
                self.log('PICK_HOME_FAILED',error=str(exc),home_error=str(home_error))
                raise RuntimeError(f'{exc}; home return failed/skipped: {home_error}') from exc
            self.log('PICK_FAILED_HOME_RETURNED',error=str(exc))
            raise
        finally:
            self.direct_platen_pick = False
        if not plan_only or scan_only:
            # Home is after the confirmed lift (or completed placement), never
            # between capture and grasp. MoveIt checks the attached object too.
            if checked_home is None:
                self.return_scan_home()
            else:
                self.return_scan_home(checked_home=checked_home)
            if scan_only:
                self.candidates=[(g,t,pre,self.inference_reference) for g,t,pre,_ in self.candidates]
            self.phase='SCAN_DONE' if scan_only else 'PLACE_DONE' if place else 'PICK_DONE'
            self.detail='Three-view scan completed; returned home. Gripper not operated.' if scan_only else 'Placement completed; returned home.' if place else 'Lift completed; returned home with gripper HOLD retained.'

    def _single_pick(self,plan_only=False,place=False,scan_only=False):
        from grasp_search import pose
        self.placing=place
        _,q=self.state(True);self.pick_right={k:v for k,v in q.items() if k.startswith(other_arm(self)+'_')}
        selected={}
        lift_m=.05
        def observe():
            self.phase='PICK_OBSERVE';self.detail='Planning one observation pose'
            views = ((platen_view(self.region),) if getattr(self, 'direct_platen_pick', False) is True
                     else observation_candidates(self.region, 0))
            for cam in views:
                self.pick_check();target=cam@np.linalg.inv(self.tcp_camera);r=self.preview_one(target)
                if r.error_code.val==1 and r.trajectory.joint_trajectory.points:
                    self.execute(target,self.pick_right);self.settle(self.pick_right);return
            raise RuntimeError('No feasible observation pose for current region')
        def capture():
            self.phase='CAPTURE'
            if getattr(self.a,'grasp_backend','graspnet')=='yolo_foundationpose':self.capture_three_views()
            else:self.capture(0)
        def prepare():
            nonlocal lift_m
            if not self.candidates:raise RuntimeError('No grasp candidates from one scan; inspect detection result')
            if getattr(self,'direct_platen_pick',False) is True:
                self.pick_world_object(measured_fingers_only=True)
                # Leave the TCP position tolerance (5 mm) above the entire sweep.
                # Both options still require measured rise >=35 mm plus uncertainty,
                # a checked loaded withdrawal and HOME before approaching.
                dims=self.pick_object.primitives[0].dimensions
                bounds=getattr(self,'platen_bounds',())
                for rise in (.05,.04):
                    if platen_lift_clear(self.specimen_world,dims,bounds,rise=rise+.005):
                        lift_m=rise
                        self.log('PLATEN_LIFT_PLAN',rise_m=rise,clearance_m=.005)
                        break
                else:
                    raise RuntimeError('Observed obstacle intersects specimen lift; no approach')
            else:
                self.pick_world_object()
        def select():
            _,measured=self.pick_check()
            self.pick_open_fingers={name:measured[name] for name in
                (arm(self)+'_gripper_joint1',arm(self)+'_gripper_joint2')}
            self.phase='PICK_PLAN'
            for i,g,target,pre in pick_options(self):
                self.pick_check()
                if not 0<float(g[1])<=.08:continue
                lifted=target.copy();lifted[2,3]+=lift_m
                diagnostics={}
                try:
                    if getattr(self,'direct_platen_pick',False) is True:
                        pitch=math.degrees(math.asin(float(np.clip(-target[2,0],-1,1))))
                        diagnostics.update(stage='exact_ik',pitch_deg=round(pitch,1))
                        state=self.pick_pregrasp_state(target,pre)
                        if state is None:
                            raise RuntimeError('No collision-free exact IK for approach')
                        # Screen both straight segments before the expensive global
                        # move. Check again below from its actual planned endpoint.
                        state=self.pick_open_state(state)
                        diagnostics['stage']='entry_screen'
                        entry=self.pick_cartesian(state,target)
                        self.pick_check()
                        diagnostics['stage']='lift_screen'
                        self.pick_cartesian(self.pick_end_state(state,entry),lifted)
                        self.pick_check()
                        diagnostics['stage']='pregrasp'
                    elif getattr(self.a,'grasp_backend','graspnet') in ('yolo_obb','yolo_foundationpose') and not self.pick_candidate_reachable(target,pre):
                        self.log('PICK_REJECTED',index=i,reason='No collision-free exact IK for approach');continue
                    r=self.preview_one(pre)
                    if r.error_code.val!=1 or not r.trajectory.joint_trajectory.points:continue
                    state=self.pick_end_state(r.trajectory_start,r.trajectory)
                    # Read both coupled carriage positions from the same observation.
                    # Use both measured values from the completed open command.
                    state=self.pick_open_state(state)
                    if diagnostics:diagnostics['stage']='entry'
                    approach=self.pick_cartesian(state,target)
                    if diagnostics:diagnostics['stage']='lift'
                    contact=self.pick_end_state(state,approach)
                    lift=self.pick_cartesian(contact,lifted)
                    plan=dict(index=i,target=target,pre=pre,lift=lifted)
                    if getattr(self,'direct_platen_pick',False) is True:
                        diagnostics['stage']='loaded_return'
                        plan['loaded']=check_platen_return(self,contact,target,lift)
                    if place:self.prepare_place(plan,contact)
                    selected.update(plan)
                    from grasp_candidate_display import select_planned_grasp
                    select_planned_grasp(self,i,target)
                    self.log('PICK_SELECTED',index=i,width=float(g[1]),score=float(g[0]),target=target.tolist())
                    return selected
                except RuntimeError as exc:self.log('PICK_REJECTED',index=i,reason=str(exc),**diagnostics)
            if getattr(self, 'direct_platen_pick', False) is True:
                raise RuntimeError('No candidate passed approach, loaded lift and HOME checks; no approach started')
            raise RuntimeError('No candidate has a complete collision-checked approach and lift')
        def approach(plan):
            self.phase='PICK_APPROACH'
            self.execute(plan['pre'],self.pick_right)
            getattr(self,'settle_handoff',self.settle)(self.pick_right)
            req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE
            start=self.pick_live_start(self.pick_service(self.pick_scene,req).scene.robot_state)
            insertion=self.pick_cartesian(start,plan['target'])
            if self.direct_platen_pick:
                end=self.pick_end_state(start,insertion).joint_state
                check_platen_path(plan['loaded'][0],start=dict(zip(end.name,end.position)))
            self.pick_run_trajectory(insertion)
            if getattr(self,'direct_platen_pick',False) is True:
                from rebot_vr_mock.grasp_geometry import fk
                _,q=self.pick_check()
                verify_platen_contact(self,plan['target'],fk(self.model,q)[arm(self)+'_tcp'],q,closed=False)
                check_platen_path(plan['loaded'][0],start=q)
        def lift(plan):
            from rebot_vr_mock.grasp_geometry import fk
            _,q=self.pick_check();self.pick_contact_tcp=fk(self.model,q)[arm(self)+'_tcp']
            if getattr(self,'direct_platen_pick',False) is True:
                verify_platen_contact(self,plan['target'],self.pick_contact_tcp,q,closed=True)
            self.phase='PICK_LIFT'
            self.pick_attach_object()
            if self.direct_platen_pick:
                run_platen_segment(self,plan['loaded'],lifting=True)
            else:
                state=self.pick_live_start(read_robot_state(self))
                self.pick_run_trajectory(self.place_motion_plan(plan['lift'],state) if place else self.pick_cartesian(state,plan['lift']), for_capture=True)
            self.verify_lift(self.pick_contact_tcp,self.specimen_world,self.pick_object.primitives[0].dimensions)
            if not self.direct_platen_pick:
                self.phase='PICK_DONE';self.detail='Specimen observed after 5 cm lift.'
        if getattr(self.a,'grasp_backend','graspnet')=='yolo_foundationpose':self.assert_scan_empty()
        if plan_only:
            self.phase='CAPTURE'
            self.settle(self.pick_right)
            self.capture(0)
            prepare();select()
            self.phase='PICK_PLANNED'
            self.detail=('Approach, loaded lift and HOME checked; no motion executed'
                         if getattr(self, 'direct_platen_pick', False) is True else
                         'Pick route planned from the stationary wrist view at the measured finger opening')
            return
        if scan_only:
            observe();capture();return
        run_single_pick(SimpleNamespace(observe=observe,capture=capture,prepare=prepare,select=select,
            open=lambda:self.pick_gripper(True),approach=approach,close=lambda:self.pick_gripper(False),lift=lift))
        if place:self.run_place(selected)
        if self.direct_platen_pick:return selected['loaded'][1:]
