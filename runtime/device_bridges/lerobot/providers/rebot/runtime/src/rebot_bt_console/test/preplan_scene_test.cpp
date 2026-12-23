#include "rebot_bt_console/preplan_scene.hpp"
#include <iostream>

using Scene = moveit_msgs::msg::PlanningScene;

int main() {
  Scene original;
  original.robot_model_name = "test_cell";
  auto& tool = original.robot_state.attached_collision_objects.emplace_back();
  tool.object.id = "specimen";
  tool.link_name = tool.object.header.frame_id = "left_tcp";
  auto& tf = original.fixed_frame_transforms.emplace_back();
  tf.header.frame_id = "bed_preview";
  tf.child_frame_id = "world";
  for (auto id : {"table", "bed"}) {
    auto& obj = original.world.collision_objects.emplace_back();
    obj.id = id;
    obj.header.frame_id = "world";
  }
  int failures = 0;
  auto check = [&](Scene a, Scene b, bool reusable, const char* label) {
    rebot_bt::normalize_preplan_scene(a, "world");
    rebot_bt::normalize_preplan_scene(b, "world");
    const auto change = rebot_bt::preplan_scene_change(a, b);
    if (change.empty() != reusable) {
      std::cerr << label << ": " << change << '\n';
      ++failures;
    }
  };
  auto preview = original;
  preview.fixed_frame_transforms.front().transform.translation.z = .001;
  check(original, preview, true, "unused bed preview");
  auto display = preview;
  display.name = "live";
  display.object_colors.emplace_back().id = "bed";
  std::reverse(display.world.collision_objects.begin(), display.world.collision_objects.end());
  display.world.collision_objects.front().header.stamp.sec = 1;
  check(original, display, true, "metadata and ordering");
  display.world.collision_objects.front().pose.position.z = .00001;
  check(original, display, false, "physical bed moved");
  auto changed = original;
  changed.robot_state.attached_collision_objects.front().object.pose.position.x += .00001;
  check(original, changed, false, "grasp changed");
  changed = original;
  changed.robot_state.attached_collision_objects.clear();
  check(original, changed, false, "payload removed");
  changed = original;
  changed.allowed_collision_matrix.entry_names.push_back("left_tcp");
  check(original, changed, false, "ACM changed");
  changed = original;
  changed.link_padding.emplace_back().padding = .001;
  check(original, changed, false, "padding changed");
  changed = original;
  changed.world.octomap.octomap.data.push_back(1);
  check(original, changed, false, "octomap changed");
  auto map = changed;
  map.fixed_frame_transforms = preview.fixed_frame_transforms;
  check(map, changed, false, "octomap transform changed");
  original.world.collision_objects.back().header.frame_id = "bed_preview";
  preview.world.collision_objects.back().header.frame_id = "bed_preview";
  check(original, preview, false, "referenced frame changed");
  return failures != 0;
}
