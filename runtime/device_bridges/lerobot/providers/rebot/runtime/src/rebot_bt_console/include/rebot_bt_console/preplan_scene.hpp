#pragma once
#include <moveit_msgs/msg/planning_scene.hpp>
#include <algorithm>
#include <string>

namespace rebot_bt {

// Only canonicalize the comparison copy, after constructing the full live
// planning scene. The eligible graphs use world targets and link-local tools.
inline void normalize_preplan_scene(moveit_msgs::msg::PlanningScene& msg,
                                    const std::string& model_frame) {
  msg.name.clear();
  msg.object_colors.clear();
  auto& state = msg.robot_state;
  state.joint_state = {};  // measured joints and retained targets are read again
  state.multi_dof_joint_state.header.stamp = {};
  auto& map = msg.world.octomap;
  map.header.stamp = {};
  map.octomap.header.stamp = {};
  bool self_contained = model_frame == "world" && map.octomap.data.empty() &&
                        state.multi_dof_joint_state.joint_names.empty();
  auto& objects = msg.world.collision_objects;
  for (auto& obj : objects) {
    obj.header.stamp = {};
    self_contained &= obj.header.frame_id == model_frame;
  }
  auto& tools = state.attached_collision_objects;
  for (auto& tool : tools) {
    tool.object.header.stamp = {};
    tool.detach_posture.header.stamp = {};
    self_contained &= !tool.link_name.empty() && tool.object.header.frame_id == tool.link_name;
  }
  // MoveIt also exports changing preview TFs. Retain the full TF chain if
  // even one collision shape needs an external frame.
  if (self_contained) msg.fixed_frame_transforms.clear();
  for (auto& tf : msg.fixed_frame_transforms) tf.header.stamp = {};
  std::stable_sort(objects.begin(), objects.end(), [](const auto& a, const auto& b) {
    return a.id < b.id;
  });
  std::stable_sort(tools.begin(), tools.end(), [](const auto& a, const auto& b) {
    return a.object.id < b.object.id;
  });
}

inline std::string preplan_scene_change(const moveit_msgs::msg::PlanningScene& before,
                                        const moveit_msgs::msg::PlanningScene& now) {
  if (before.robot_model_name != now.robot_model_name || before.is_diff != now.is_diff)
    return "scene model or scope changed";
  if (before.robot_state != now.robot_state) return "attachment or multi-DOF state changed";
  if (before.allowed_collision_matrix != now.allowed_collision_matrix) return "collision permissions changed";
  if (before.link_padding != now.link_padding || before.link_scale != now.link_scale)
    return "link padding or scale changed";
  if (before.fixed_frame_transforms != now.fixed_frame_transforms) return "collision frame changed";
  if (before.world.octomap != now.world.octomap) return "octomap changed";
  const auto& a = before.world.collision_objects;
  const auto& b = now.world.collision_objects;
  if (a.size() != b.size()) return "collision object count changed";
  for (size_t i = 0; i < a.size(); ++i)
    if (a[i] != b[i]) return "collision object changed: " + a[i].id;
  return {};
}

}  // namespace rebot_bt
