"""Load the exact frozen Isaac collision geometry into the isolated planner."""
import json
import os
import time
from pathlib import Path
import rclpy
from rclpy.node import Node
from geometry_msgs.msg import Point, Pose
from shape_msgs.msg import Mesh, MeshTriangle
from moveit_msgs.msg import PlanningScene, CollisionObject, AllowedCollisionEntry, PlanningSceneComponents
from moveit_msgs.srv import ApplyPlanningScene, GetPlanningScene
from scene_contract import localize_colliders
from scipy.spatial.transform import Rotation


def main():
    if os.environ.get('ROS_DOMAIN_ID') != '75':raise RuntimeError('Wrong ROS domain')
    rclpy.init();node=Node('isaac_scene_loader')
    client=node.create_client(ApplyPlanningScene,'/apply_planning_scene')
    if not client.wait_for_service(timeout_sec=40):raise RuntimeError('MoveIt scene unavailable')
    scene=PlanningScene(is_diff=True);scene.robot_state.is_diff=True
    snapshot=json.loads(Path('/sim/scene-snapshot.json').read_text())
    data=localize_colliders(json.loads(Path('/sim/collisions.json').read_text()),snapshot)
    current=node.create_client(GetPlanningScene,'/get_planning_scene')
    if not current.wait_for_service(timeout_sec=15):raise RuntimeError('Scene query unavailable')
    future=current.call_async(GetPlanningScene.Request(components=PlanningSceneComponents(components=PlanningSceneComponents.ALLOWED_COLLISION_MATRIX)))
    rclpy.spin_until_future_complete(node,future,timeout_sec=15)
    acm=future.result().scene.allowed_collision_matrix
    # Intentional assembly contacts between fixed furniture, not moving links.
    for a,b in [('ax4lab_desk_fixed','table_top'),('ax4lab_desk_fixed','table_underframe'),('ax4lab_foamboard_fixed','table_top')]:
        for name in (a,b):
            if name not in acm.entry_names:
                acm.entry_names.append(name)
                for row in acm.entry_values:row.enabled.append(False)
                acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
        i,j=acm.entry_names.index(a),acm.entry_names.index(b)
        acm.entry_values[i].enabled[j]=True;acm.entry_values[j].enabled[i]=True
    from equipment_scene import scale_scene
    scale=scale_scene(snapshot,acm)
    scene.allowed_collision_matrix=scale.allowed_collision_matrix
    scene.world.collision_objects.extend(scale.world.collision_objects)
    scene.object_colors.extend(scale.object_colors)
    for name,(frame,parts) in data.items():
        if name.startswith('cas_scale_'):continue
        obj=CollisionObject(id=name,operation=CollisionObject.ADD);obj.header.frame_id='world'
        obj.pose.position.x,obj.pose.position.y,obj.pose.position.z=map(float,frame[:3,3])
        q=Rotation.from_matrix(frame[:3,:3]).as_quat()
        obj.pose.orientation.x,obj.pose.orientation.y,obj.pose.orientation.z,obj.pose.orientation.w=map(float,q)
        for part in parts:
            obj.meshes.append(Mesh(vertices=[Point(x=v[0],y=v[1],z=v[2]) for v in part['vertices']],
                                   triangles=[MeshTriangle(vertex_indices=t) for t in part['triangles']]))
            obj.mesh_poses.append(Pose());obj.mesh_poses[-1].orientation.w=1.
        scene.world.collision_objects.append(obj)
    future=client.call_async(ApplyPlanningScene.Request(scene=scene))
    rclpy.spin_until_future_complete(node,future,timeout_sec=40)
    if not future.done() or not future.result().success:raise RuntimeError('Collision scene rejected')
    Path('/sim/planning-scene-ready.json').write_text(json.dumps({'objects':list(data),'success':True,'timestamp':time.time()}))
    node.get_logger().info('Isaac collision scene loaded: '+', '.join(data))
    node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
