#pragma once
#include <moveit_msgs/msg/planning_scene.hpp>
#include <algorithm>
#include <iomanip>
#include <limits>
#include <sstream>

namespace rebot_bt {
// One request only: model, static world and solver settings are fixed. Meshes
// are interned by exact value equality, not a lossy hash or approximate pose.
// All poses, attachment links, touch links, joints and ACM remain in the key.
class MotionSceneKey {
public:
  std::string make(const std::string& goal, moveit_msgs::msg::PlanningScene scene) {
    auto& objects=scene.world.collision_objects;
    objects.erase(std::remove_if(objects.begin(),objects.end(),[](const auto& object){
      return object.id!="grasp_search_specimen";
    }),objects.end());
    scene.world.octomap=octomap_msgs::msg::OctomapWithPose();
    scene.name.clear();
    scene.robot_state.joint_state.header.stamp=builtin_interfaces::msg::Time();
    scene.robot_state.multi_dof_joint_state.header.stamp=builtin_interfaces::msg::Time();
    std::ostringstream key;
    key<<goal<<'\0'<<std::setprecision(std::numeric_limits<double>::max_digits10);
    auto compact=[&](auto& object){
      object.header.stamp=builtin_interfaces::msg::Time();
      key<<object.meshes.size()<<':';
      for(const auto& mesh:object.meshes) {
        auto found=std::find(meshes_.begin(),meshes_.end(),mesh);
        const auto index=static_cast<size_t>(std::distance(meshes_.begin(),found));
        if(found==meshes_.end())meshes_.push_back(mesh);
        key<<index<<';';
      }
      object.meshes.clear();
    };
    for(auto& object:scene.world.collision_objects)compact(object);
    key<<'\0';
    for(auto& attached:scene.robot_state.attached_collision_objects)compact(attached.object);
    key<<'\0';
    moveit_msgs::msg::to_block_style_yaml(scene,key);
    return key.str();
  }
private:
  std::vector<shape_msgs::msg::Mesh> meshes_;
};
}
