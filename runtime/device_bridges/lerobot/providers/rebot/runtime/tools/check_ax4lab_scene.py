"""Read-only live verification; never creates a motion/torque client."""
import json,time
from pathlib import Path
import rclpy
from rclpy.node import Node
from moveit_msgs.srv import GetPlanningScene
from moveit_msgs.msg import PlanningSceneComponents
rclpy.init();n=Node('ax4lab_scene_check');c=n.create_client(GetPlanningScene,'/get_planning_scene')
if not c.wait_for_service(timeout_sec=25):raise RuntimeError('MoveIt unavailable')
r=GetPlanningScene.Request();r.components.components=PlanningSceneComponents.WORLD_OBJECT_GEOMETRY
f=c.call_async(r);rclpy.spin_until_future_complete(n,f,timeout_sec=25)
if not f.done():raise RuntimeError('Scene query timeout')
a=[]
for o in f.result().scene.world.collision_objects:
 if o.id.startswith(('ax4lab_','cas_scale_','qm100t_')):
  p=o.pose;a.append({'id':o.id,'pose':[p.position.x,p.position.y,p.position.z,p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w],'meshes':len(o.meshes),'triangles':sum(len(m.triangles) for m in o.meshes),'primitive_poses':[[p.position.x,p.position.y,p.position.z] for p in o.primitive_poses]})
out={'timestamp':time.time(),'objects':a};Path('/workspace/.runtime/workcell-scene/moveit-verification.json').write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2));n.destroy_node();rclpy.shutdown()
