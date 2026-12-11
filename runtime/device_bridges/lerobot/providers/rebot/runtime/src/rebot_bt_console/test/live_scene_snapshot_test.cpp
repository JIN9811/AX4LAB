#ifdef NDEBUG
#undef NDEBUG
#endif
#include "rebot_bt_console/live_scene_snapshot.hpp"
#include <cassert>
#include <iostream>
using Json=nlohmann::json;
namespace fs=std::filesystem;
Json meta(const fs::path& path) { Json value;std::ifstream f(path/"snapshot.json");f>>value;return value; }
int main() {
  auto root=fs::temp_directory_path()/("rebot-scene-packets-"+std::to_string(getpid()));
  fs::create_directories(root);
  rebot_bt::SceneMeshPackets packets;
  moveit_msgs::msg::PlanningScene scene;
  moveit_msgs::msg::CollisionObject object;object.id="printer";
  shape_msgs::msg::Mesh mesh;geometry_msgs::msg::Point point;point.x=.1;mesh.vertices.push_back(point);
  object.meshes.push_back(mesh);scene.world.collision_objects.push_back(object);
  auto first=root/"one";fs::create_directory(first);
  packets.write(scene,first,Json::object());auto one=meta(first);auto id=one["meshes"][0]["id"].get<uint64_t>();
  assert(fs::exists(first/("mesh-"+std::to_string(id)+".cdr")));
  auto second=root/"two";fs::create_directory(second);scene.world.collision_objects[0].pose.position.z=.5;
  packets.write(scene,second,{{"epoch",packets.epoch()},{"known_meshes",{id}}});auto two=meta(second);
  assert(two["meshes"][0]["id"]==id);
  assert(!fs::exists(second/("mesh-"+std::to_string(id)+".cdr")));
  auto third=root/"three";fs::create_directory(third);scene.world.collision_objects[0].meshes[0].vertices[0].x=.2;
  packets.write(scene,third,{{"epoch",packets.epoch()},{"known_meshes",{id}}});auto three=meta(third);
  assert(three["meshes"][0]["id"]!=id);assert(packets.size()==1);
  auto fourth=root/"four";fs::create_directory(fourth);
  packets.write(scene,fourth,{{"epoch","restarted"},{"known_meshes",{three["meshes"][0]["id"]}}});
  assert(fs::exists(fourth/("mesh-"+three["meshes"][0]["id"].dump()+".cdr")));
  auto fifth=root/"five";fs::create_directory(fifth);
  moveit_msgs::msg::AttachedCollisionObject attached;attached.link_name="right_tcp";attached.object=object;
  scene.robot_state.attached_collision_objects.push_back(attached);
  packets.write(scene,fifth,Json::object());assert(meta(fifth)["meshes"].size()==2);assert(packets.size()==2);
  auto last=root/"empty";fs::create_directory(last);packets.write({},last,Json::object());assert(packets.size()==0);
  fs::remove_all(root);std::cout<<"Exact mesh reuse, replacement, restart, attachment and bounded eviction passed\n";
}
