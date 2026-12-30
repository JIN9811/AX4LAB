"""Resident, proposal-only cuRobo V2 worker. Never publishes or controls a robot."""
import json
import os
from pathlib import Path
import socket
import select
from contextlib import ExitStack
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BATCH = 4
MAX_BOXES = 64


def camera_box_spheres(half, rot, pos):
    """Cover the D405 box corners as well as its centre in the proposal model."""
    import numpy as np
    # Circumscribe each cell, rather than fitting a single row of inscribed
    # spheres through the housing. The nominal 23 x 42 x 42 mm case uses 18.
    counts = np.ceil(2 * half / .015).astype(int)
    cell_half = half / counts
    radius = float(np.linalg.norm(cell_half))
    return [dict(center=(rot @ ((2 * np.array(i) + 1) * cell_half - half) + pos).tolist(), radius=radius)
            for i in np.ndindex(*counts)]


def configuration(params, folder, side):
    """Build the active arm from the exact URDF used by the native worker."""
    import numpy as np
    import trimesh
    from scipy.spatial.transform import Rotation
    from scipy.ndimage import distance_transform_edt

    source = ET.fromstring(params['robot_description'])
    arm = ET.Element('robot', name='rebot_proposal')
    names = [f'{side}_joint{i}' for i in range(1, 7)]
    prefix = side + '_'
    links = {'world'}
    for joint in source.findall('joint'):
        name = joint.get('name')
        child = joint.find('child').get('link')
        if not child.startswith(prefix) or (joint.get('type') != 'fixed' and name not in names):
            continue
        if child not in [prefix + suffix for suffix in (
                'base_link', 'link1', 'link2', 'link3', 'link4', 'link5', 'link6',
                'gripper_end', 'tcp', 'camera_mount_link', 'camera_bottom_screw_frame', 'camera_link')]:
            continue
        links.add(child)
        arm.append(joint)
    spheres = {}
    for name in sorted(links):
        ET.SubElement(arm, 'link', name=name)
        if name in ('world', prefix + 'base_link'):
            continue
        # Low-cost proxies only. MoveIt checks exact geometry, attached bodies,
        # the opposite arm, ACM and the full workcell on every returned path.
        for geom in source.findall(f"./link[@name='{name}']/collision"):
            mesh = geom.find('geometry/mesh')
            box = geom.find('geometry/box')
            if mesh is not None:
                asset = mesh.get('filename').removeprefix('package://rebot_vr_mock/')
                shape = trimesh.load(ROOT/'src/rebot_vr_mock'/asset, force='mesh', process=False)
                shape.apply_scale(np.fromstring(mesh.get('scale','1 1 1'), sep=' '))
            elif box is not None:
                half = np.fromstring(box.get('size'), sep=' ')/2
                bounds = np.stack([-half,half])
            else:
                continue
            pose = geom.find('origin')
            rot, pos = np.eye(3), np.zeros(3)
            if pose is not None:
                rot = Rotation.from_euler('xyz', np.fromstring(pose.get('rpy','0 0 0'),sep=' ')).as_matrix()
                pos = np.fromstring(pose.get('xyz','0 0 0'),sep=' ')
            if mesh is not None:
                # Fit inscribed spheres to the actual mesh, including concavities.
                pitch = .005
                grid = shape.voxelized(pitch).fill()
                occupied = np.pad(grid.matrix,1)
                radii = distance_transform_edt(occupied)[occupied]*pitch - .5*pitch
                centers = grid.indices_to_points(np.argwhere(occupied)-1)
                score = radii.copy()
                for _ in range(28):
                    i = int(np.argmax(score))
                    if score[i] <= 0:
                        break
                    spheres.setdefault(name,[]).append(dict(center=(rot@centers[i]+pos).tolist(),radius=float(radii[i])))
                    score = np.minimum(score,np.linalg.norm(centers-centers[i],axis=1)-radii[i])
                continue
            if name == prefix + 'camera_link':
                spheres.setdefault(name, []).extend(camera_box_spheres(half, rot, pos))
                continue
            extent = bounds[1] - bounds[0]
            axis = int(extent.argmax())
            radius = max(.001, min(extent)/2)
            span = max(0., extent[axis]/2 - radius)
            for x in np.linspace(-span, span, min(16, int(np.ceil(2*span/radius))+1)):
                center = bounds.mean(0)
                center[axis] += x
                spheres.setdefault(name,[]).append(dict(center=(rot@center+pos).tolist(), radius=float(radius)))
    urdf = folder / f'{side}.urdf'
    ET.ElementTree(arm).write(urdf)
    ignore = {name:[] for name in spheres}
    srdf = ET.fromstring(params['robot_description_semantic'])
    for pair in srdf.findall('disable_collisions'):
        a,b = pair.get('link1'),pair.get('link2')
        if a in spheres and b in spheres:
            ignore[a].append(b)
    for j in arm.findall('joint'):
        a,b = j.find('parent').get('link'),j.find('child').get('link')
        if a in spheres and b in spheres and b not in ignore[a]:
            ignore[a].append(b)
    acc = [params.get(f'robot_description_planning.joint_limits.{n}.max_acceleration',1.) for n in names]
    kin = dict(format_version=2.,base_link='world',tool_frames=[prefix+'tcp'],urdf_path=str(urdf),
               collision_link_names=list(spheres),collision_spheres=spheres,collision_sphere_buffer=0.,
               self_collision_ignore=ignore,self_collision_buffer={k:0. for k in spheres},
               cspace=dict(joint_names=names, max_acceleration=acc,max_jerk=100.,
                           default_joint_position=[0.]*6,null_space_weight=[1.]*6,cspace_distance_weight=[1.]*6))
    return dict(robot_cfg=dict(kinematics=kin)),names


class Planner:
    def __init__(self, params, folder, side):
        from curobo.batch_motion_planner import BatchMotionPlanner, MotionPlannerCfg
        cfg, self.names = configuration(params, folder, side)
        self.side = side
        self.planner = BatchMotionPlanner(MotionPlannerCfg.create(
            robot=cfg, max_batch_size=BATCH, collision_cache={'cuboid':MAX_BOXES},
            enable_inverse_dynamics=False, use_cuda_graph=True))
        self.boxes = None
        self.solve([[[0.]*6,[.05]*6]], [])
        self.pose_planner = None
        if os.environ.get('REBOT_CUROBO_POSE_QUEUE', '1') != '0':
            try:
                # Pose and C-space solves use different CUDA graph signatures.
                # Keep the established joint solver available on any pose failure.
                solver = BatchMotionPlanner(MotionPlannerCfg.create(
                    robot=cfg, max_batch_size=BATCH, collision_cache={'cuboid':MAX_BOXES},
                    enable_timeopt=False, enable_inverse_dynamics=False, use_cuda_graph=True))
                self.pose_planner = solver
                self.pose_boxes = None
                self._warm_poses()
            except Exception as exc:
                self.pose_planner = None
                print('Pose queue disabled for', side, exc, flush=True)

    def _warm_poses(self):
        # Exercise the exact request layout and the obstacle kernels before
        # publishing readiness. Synthetic joint states stay inside cuRobo.
        import torch
        from curobo.types import JointState
        targets = torch.tensor([[.05*i, .7, .8, .2, .35, .1] for i in range(BATCH)],
                               device='cuda', dtype=torch.float32)
        q = JointState.from_position(targets, joint_names=self.names)
        pose = self.pose_planner.compute_kinematics(q).tool_poses.as_goal()
        xyz = pose.position.reshape(BATCH,3)
        xyzw = pose.quaternion.reshape(BATCH,4)[:, [1,2,3,0]]
        poses = torch.cat([xyz,xyzw],dim=1).cpu().tolist()
        starts = [[0.]*6 for _ in range(BATCH)]
        # Simple FK goals normally exit IK before optimization. Force its
        # full CUDA graph to compile once, then restore the runtime policy.
        ik = self.pose_planner.ik_solver.config
        early = ik.exit_early
        try:
            ik.exit_early = False
            self.solve_poses(starts, poses, [[.1,.1,.1,10.,10.,10.,1.,0.,0.,0.]])
        finally:
            ik.exit_early = early
        self.solve_poses(starts, poses, [])
        self.pose_planner.reset_seed()

    @staticmethod
    def _update(solver, boxes):
        from curobo.scene import Scene, Cuboid
        if len(boxes) > MAX_BOXES:
            raise ValueError('Unexpected scene capacity')
        solver.clear_scene_cache()
        if boxes:
            solver.update_world(Scene(cuboid=[
                Cuboid(name=str(i), dims=b[:3], pose=b[3:]) for i,b in enumerate(boxes)]))
        return boxes

    def solve_poses(self, starts, poses, boxes):
        """One four-wide IK and trajectory batch. No result controls hardware."""
        import torch
        from curobo.types import JointState, GoalToolPose
        count = len(poses)
        if self.pose_planner is None or not 0 < count <= BATCH or len(starts) != count:
            raise ValueError('Invalid pose batch')
        if boxes != self.pose_boxes:
            self.pose_boxes = None
            self.pose_boxes = self._update(self.pose_planner, boxes)
        def tensor(rows, width):
            padded = rows + [rows[-1]] * (BATCH-count)
            values = torch.tensor(padded, device='cuda', dtype=torch.float32)
            if values.shape != (BATCH, width) or not torch.isfinite(values).all():
                raise ValueError('Invalid pose batch dimensions or values')
            return values
        x = tensor(poses, 7)
        goals = GoalToolPose(tool_frames=[self.side+'_tcp'],
            position=x[:, :3].contiguous().view(BATCH,1,1,1,3),
            quaternion=x[:, [6,3,4,5]].contiguous().view(BATCH,1,1,1,4))
        start = JointState.from_position(tensor(starts, 6), joint_names=self.names)
        result = self.pose_planner.plan_pose(goals, start, max_attempts=1,
                                              enable_graph_attempt=1, finetune_attempts=0)
        if result is None:
            return [[] for _ in range(count)]
        return self._paths(result, count)

    def solve(self, pairs, boxes):
        import torch
        from curobo.types import JointState
        if not 0<len(pairs)<=BATCH:
            raise ValueError('Unexpected batch size')
        if boxes != self.boxes:
            self.boxes = None
            self.boxes = self._update(self.planner, boxes)
        batch = torch.tensor(pairs+[pairs[-1]]*(BATCH-len(pairs)), device='cuda',dtype=torch.float32)
        if tuple(batch.shape)!=(BATCH,2,6) or not torch.isfinite(batch).all():
            raise ValueError('Invalid joint batch')
        def state(i):
            return JointState.from_position(batch[:,i].contiguous(),joint_names=self.names)
        result=self.planner.plan_cspace(goal_states=state(1),current_state=state(0),
                                        max_attempts=1,enable_graph_attempt=1)
        return self._paths(result, len(pairs))

    def _paths(self, result, count):
        if result.interpolated_trajectory.joint_names!=self.names:
            raise ValueError('Unexpected result joint order')
        pos=result.interpolated_trajectory.position.reshape(BATCH,-1,6).cpu().numpy()
        n=result.interpolated_last_tstep.flatten().cpu().tolist()
        ok=result.success.flatten().cpu().tolist()
        return [pos[i,:n[i]].tolist() if ok[i] and 1<n[i]<=len(pos[i]) else [] for i in range(count)]


def solve_pending(planners, requests):
    """Put concurrent MTC goals for identical robot/world inputs in one CUDA call."""
    groups = {}
    for conn, data in requests:
        planner = planners[data['side']]
        if 'poses' in data:
            if data['names'] != planner.names:
                raise ValueError('Joint order mismatch')
            paths = planner.solve_poses(data['starts'], data['poses'], data['boxes'])
            try:
                conn.sendall(json.dumps(paths, allow_nan=False, separators=(',', ':')).encode())
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            continue
        if data['names'] != planner.names or not 1 <= len(data['pairs']) <= BATCH:
            raise ValueError('Unexpected batch size or joint order')
        key = (data['side'], json.dumps(data['boxes'], separators=(',', ':')))
        groups.setdefault(key, []).append((conn, data))
    for (side, _), items in groups.items():
        unique, lookup, replies = [], {}, []
        for conn, data in items:
            indices = []
            for pair in data['pairs']:
                key = tuple(tuple(q) for q in pair)
                if key not in lookup:
                    lookup[key] = len(unique)
                    unique.append(pair)
                indices.append(lookup[key])
            replies.append((conn, indices))
        results = []
        for i in range(0, len(unique), BATCH):
            results.extend(planners[side].solve(unique[i:i+BATCH], items[0][1]['boxes']))
        for conn, indices in replies:
            try:
                payload = [results[i] for i in indices]
                conn.sendall(json.dumps(payload,allow_nan=False,separators=(',',':')).encode())
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                continue  # Losing candidates can disconnect before the winner.


def serve(folder, parent):
    import yaml
    import torch
    start=time.monotonic()
    params=yaml.safe_load((folder/'params.yaml').read_text())['graspnet_pick_planner']['ros__parameters']
    planners={}
    for side in ('left','right'):
        planners[side]=Planner(params,folder,side)
        if os.getppid()!=parent:
            return
    status=dict(state='ready',batch=BATCH,arms=list(planners),gpu=torch.cuda.get_device_name(),
                pose_queue=[side for side,p in planners.items() if p.pose_planner is not None],
                reserved_mib=torch.cuda.memory_reserved()/2**20,preload_s=time.monotonic()-start)
    with socket.socket(socket.AF_UNIX) as server:
        os.chdir(folder)
        server.bind('gpu.sock')
        server.listen(8)
        server.settimeout(1.)
        (folder/'gpu.json').write_text(json.dumps(status))
        while os.getppid()==parent:
            try:
                conn,_=server.accept()
            except socket.timeout:
                continue
            with ExitStack() as clients:
                try:
                    pending = []
                    deadline = time.monotonic() + .0015
                    while True:
                        clients.enter_context(conn)
                        conn.settimeout(.1)
                        with conn.makefile('rb') as stream:
                            data = json.loads(stream.readline(65536))
                        pending.append((conn, data))
                        if len(pending) >= BATCH or not select.select(
                                [server], [], [], max(0., deadline-time.monotonic()))[0]:
                            break
                        conn, _ = server.accept()
                    solve_pending(planners, pending)
                except (BrokenPipeError,ConnectionResetError,TimeoutError):
                    continue
                except Exception as exc:
                    print('GPU proposal unavailable:',exc,flush=True)


if __name__=='__main__':
    os.umask(0o077)
    serve(Path(sys.argv[1]),int(sys.argv[2]))
