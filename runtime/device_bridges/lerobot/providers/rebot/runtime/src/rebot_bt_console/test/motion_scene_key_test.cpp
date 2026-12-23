#include "rebot_bt_console/motion_scene_key.hpp"
#include <iostream>
int main() {
  int failures=0;
  auto check=[&](bool okay,const char* text){std::cout<<(okay?"PASS ":"FAIL ")<<text<<'\n';failures+=!okay;};
  rebot_bt::MotionSceneKey keys;
  moveit_msgs::msg::PlanningScene scene;
  scene.robot_state.joint_state.name={"left_joint1"};scene.robot_state.joint_state.position={.1};
  moveit_msgs::msg::AttachedCollisionObject tool;tool.object.id="finger";tool.link_name="left_tcp";
  shape_msgs::msg::Mesh mesh;mesh.vertices.resize(2000);mesh.triangles.resize(2000);
  for(size_t i=0;i<mesh.vertices.size();++i){mesh.vertices[i].x=i*.001;mesh.triangles[i].vertex_indices={0,1,2};}
  tool.object.meshes={mesh};tool.object.mesh_poses.resize(1);tool.object.mesh_poses[0].orientation.w=1.;
  scene.robot_state.attached_collision_objects={tool};
  auto key=keys.make("goal",scene);
  check(key.size()<10000,"mesh arrays are interned instead of repeated in each path key");
  check(keys.make("goal",scene)==key,"identical full state shares a key");
  auto changed=scene;changed.robot_state.joint_state.position[0]+=1e-9;
  check(keys.make("goal",changed)!=key,"nearby joint state is not treated as identical");
  changed=scene;changed.robot_state.attached_collision_objects[0].object.meshes[0].vertices[0].z=.001;
  check(keys.make("goal",changed)!=key,"changed mesh vertices invalidate reuse");
  changed=scene;changed.robot_state.attached_collision_objects[0].object.meshes[0].triangles[0].vertex_indices={0,1,3};
  check(keys.make("goal",changed)!=key,"changed mesh topology invalidates reuse");
  changed=scene;changed.robot_state.attached_collision_objects[0].object.mesh_poses[0].position.z=.001;
  check(keys.make("goal",changed)!=key,"changed attachment pose invalidates reuse");
  changed=scene;changed.robot_state.attached_collision_objects[0].touch_links={"left_link6"};
  check(keys.make("goal",changed)!=key,"changed attachment contacts invalidate reuse");
  changed=scene;changed.allowed_collision_matrix.default_entry_names={"finger"};changed.allowed_collision_matrix.default_entry_values={true};
  check(keys.make("goal",changed)!=key,"changed collision permissions invalidate reuse");
  changed=scene;changed.robot_state.attached_collision_objects.clear();
  check(keys.make("goal",changed)!=key,"removed attachment invalidates reuse");
  check(keys.make("other goal or seed",scene)!=key,"different goal or seed invalidates reuse");
  changed=scene;changed.robot_state.joint_state.header.stamp.sec=17;
  check(keys.make("goal",changed)==key,"timestamp normalization remains unchanged");
  auto object=tool.object;object.id="grasp_search_specimen";scene.world.collision_objects={object};
  key=keys.make("goal",scene);changed=scene;changed.world.collision_objects[0].meshes[0].vertices[0].z=.002;
  check(keys.make("goal",changed)!=key,"world specimen mesh remains in the exact key");
  return failures?1:0;
}
