"""Common equipment state for MoveIt and Isaac; never connects to hardware."""
import json
import math
import struct
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent


class EquipmentState:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.asset = json.loads((self.root / 'exports/asset_manifest.json').read_text())
        self.pose = self.asset['parameters']['default_pose'].copy()
        self.configuration = {'door_installed': True}
        self._mesh_cache = {}

    def configure(self, *, door_installed):
        if not isinstance(door_installed, bool):
            raise ValueError('door_installed must be a boolean')
        self.configuration['door_installed'] = door_installed

    def update(self, **values):
        candidate = self.pose | values
        for key, value in candidate.items():
            if key not in self.asset['parameters']['limits']:
                raise ValueError(f'Unknown equipment state: {key}')
            lo, hi = self.asset['parameters']['limits'][key]
            if not math.isfinite(value) or not lo <= value <= hi:
                raise ValueError(f'{key} must be within [{lo}, {hi}]')
        self.pose = candidate

    def transforms(self):
        world = {}
        for name, link in self.asset['links'].items():
            t = np.eye(4)
            t[:3, 3] = link['origin']
            if link.get('joint'):
                q = self.pose[link['key']] * link.get('multiplier', 1)
                a = np.array(link['axis'], dtype=float)
                if link['type'] == 'prismatic':
                    t[:3, 3] += a * q / 1000
                else:
                    q = math.radians(q)
                    x, y, z = a
                    skew = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
                    t[:3, :3] = np.eye(3) + math.sin(q)*skew + (1-math.cos(q))*(skew@skew)
            world[name] = world[link['parent']] @ t if link['parent'] else t
        return world

    def joint_positions(self):
        return {'x2d_'+c['joint']: self.pose[c['key']] * c.get('multiplier', 1) *
                (.001 if c['type']=='prismatic' else math.pi/180)
                for c in self.asset['links'].values() if c.get('joint')}

    def deformed_vertices(self, item):
        return (np.array(item['vertices']) + np.array(item['dx'])*(self.pose['head_x_mm']-128)
                + np.array(item['dy'])*(self.pose['head_y_mm']-128))

    def apply_usd(self, stage, prim_path='/X2D'):
        """Call before each physics step for kinematic equipment updates.

        Writes link transforms relative to the equipment root, which may itself
        have a world placement. Does not enable timeline, joints or motor drives.
        """
        from pxr import Gf, UsdGeom, UsdPhysics
        for name, t in self.transforms().items():
            prim = stage.GetPrimAtPath(prim_path+'/'+name)
            if not prim:
                raise ValueError(f'Missing equipment link: {prim_path}/{name}')
            UsdGeom.Xformable(prim).GetOrderedXformOps()[0].Set(Gf.Matrix4d(*t.T.ravel().tolist()))

        installed = self.configuration['door_installed']
        door = stage.GetPrimAtPath(prim_path+'/door')
        UsdGeom.Imageable(door).CreateVisibilityAttr().Set('inherited' if installed else 'invisible')
        for item in self.asset['colliders']:
            if item['link'] == 'door':
                collider = stage.GetPrimAtPath(f"{prim_path}/door/Collisions/{item['name']}")
                UsdPhysics.CollisionAPI(collider).CreateCollisionEnabledAttr().Set(installed)

        for item in self.asset.get('deforming_parts', []):
            vertices=self.deformed_vertices(item)
            for folder in ('Visuals','Collisions'):
                mesh=UsdGeom.Mesh(stage.GetPrimAtPath(f"{prim_path}/{item['link']}/{folder}/{item['name']}"))
                mesh.GetPointsAttr().Set(vertices.tolist())
                mesh.GetExtentAttr().Set([Gf.Vec3f(*vertices.min(0)),Gf.Vec3f(*vertices.max(0))])

    def moveit_scene(self, frame_id='x2d_base', object_prefix='x2d', stamp=None):
        """Construct an atomic PlanningScene diff, without publishing it.

        `frame_id` must be the calibrated printer-base TF in the robot's scene.
        Every body is updated together, so a moving bed cannot leave stale
        collision geometry behind. Caller uses /apply_planning_scene explicitly.
        """
        from geometry_msgs.msg import Point, Pose
        from shape_msgs.msg import Mesh, MeshTriangle
        from moveit_msgs.msg import CollisionObject, PlanningScene
        scene = PlanningScene(is_diff=True)
        scene.robot_state.is_diff = True
        transforms = self.transforms()
        deform={item['name']:item for item in self.asset.get('deforming_parts',[])}
        for name in self.asset['links']:
            obj = CollisionObject(id=f'{object_prefix}/{name}', operation=CollisionObject.ADD)
            obj.header.frame_id = frame_id
            if stamp is not None:
                obj.header.stamp = stamp
            if name == 'door' and not self.configuration['door_installed']:
                obj.operation = CollisionObject.REMOVE
                scene.world.collision_objects.append(obj)
                continue
            t = transforms[name]
            # Meshes stay link-local. MoveIt carries the current rigid transform
            # in mesh_poses instead of rewriting every triangle on each update.
            rot=t[:3,:3];trace=float(np.trace(rot))
            if trace>0:
                scale=2*math.sqrt(trace+1);qw=scale/4
                qx=(rot[2,1]-rot[1,2])/scale;qy=(rot[0,2]-rot[2,0])/scale;qz=(rot[1,0]-rot[0,1])/scale
            else:
                i=int(np.argmax(np.diag(rot)));j=(i+1)%3;k=(i+2)%3
                scale=2*math.sqrt(1+rot[i,i]-rot[j,j]-rot[k,k]);q=[0.,0.,0.]
                q[i]=scale/4;q[j]=(rot[j,i]+rot[i,j])/scale;q[k]=(rot[k,i]+rot[i,k])/scale
                qw=(rot[k,j]-rot[j,k])/scale;qx,qy,qz=q
            pose=Pose();pose.position.x,pose.position.y,pose.position.z=map(float,t[:3,3])
            pose.orientation.x=qx;pose.orientation.y=qy;pose.orientation.z=qz;pose.orientation.w=qw
            for collider in self.asset['colliders']:
                if collider['link'] != name:continue
                key=(collider['name'],self.pose['head_x_mm'],self.pose['head_y_mm']) if collider['name'] in deform else (collider['name'],)
                cached=self._mesh_cache.get(collider['name'])
                if cached is None or cached[0]!=key:
                    data=(self.root/'exports'/collider['mesh']).read_bytes()
                    count=struct.unpack_from('<I',data,80)[0]
                    if len(data)!=84+50*count:raise ValueError('Expected exported binary STL')
                    dtype=np.dtype([('normal','<f4',(3,)),('points','<f4',(3,3)),('attr','<u2')])
                    points=np.frombuffer(data,dtype=dtype,offset=84,count=count)['points'].reshape(-1,3)
                    vertices,inverse=np.unique(points,axis=0,return_inverse=True)
                    if collider['name'] in deform:
                        item=deform[collider['name']]
                        lookup={tuple(np.asarray(v,dtype=np.float32)):q for v,q in zip(item['vertices'],self.deformed_vertices(item))}
                        vertices=np.array([lookup[tuple(v)] for v in vertices])
                    mesh=Mesh()
                    mesh.vertices=[Point(x=float(v[0]),y=float(v[1]),z=float(v[2])) for v in vertices]
                    mesh.triangles=[MeshTriangle(vertex_indices=list(map(int,tri))) for tri in inverse.reshape(-1,3)]
                    self._mesh_cache[collider['name']]=(key,mesh)
                obj.meshes.append(self._mesh_cache[collider['name']][1])
                obj.mesh_poses.append(pose)
            if obj.meshes:scene.world.collision_objects.append(obj)
        return scene
