#pragma once

#include "rebot_bt_console/mtc_task_spec.hpp"
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/task_constructor/stages/modify_planning_scene.h>

namespace rebot_bt {

// The endpoint is a taught drop over the tray. An ordinary placement on a
// support must keep its detached object in the world at the placement pose.
template<typename Transfer>
std::string tray_destination(const Transfer& transfer) {
  if (transfer.operation != "run" || transfer.source != "utm_platen" ||
      transfer.destination != "held_home") return {};
  const auto& arm = transfer.transfer_arm;
  if ((arm == "left" && transfer.state == "TR") ||
      (arm == "right" && transfer.state == "TR_R")) return arm;
  return {};
}

inline bool release_graph(const NativeMtcSpec& spec, const std::string& side) {
  using K = NativeStageKind;
  const auto& s = spec.stages;
  return spec.group==side+"_arm" && spec.vision_backend.empty() && s.size()==4 &&
      s[0].kind==K::FixedState && s[0].target=="current" &&
      s[1].kind==K::MoveTo && s[1].group==side+"_gripper" && s[1].target=="open" &&
      s[2].kind==K::ModifyPlanningScene && s[2].operation=="detach" && s[2].link==side+"_tcp" &&
      s[3].kind==K::MoveTo && (s[3].group.empty() || s[3].group==spec.group) && s[3].target=="home";
}

inline bool tray_release(const NativeMtcSpec& spec, const std::string& tray_arm) {
  return !tray_arm.empty() && release_graph(spec, tray_arm) &&
         spec.stages[2].object == "grasp_search_specimen";
}

// A detach creates a world object at the TCP. At a tray the specimen falls
// away on release. Remove just that box after opening, before planning HOME.
inline void detach_specimen(moveit::task_constructor::stages::ModifyPlanningScene& stage,
                            const NativeStageSpec& edit, bool drop) {
  stage.detachObject(edit.object, edit.link);
  if (drop) stage.setCallback([id = edit.object](const planning_scene::PlanningScenePtr& scene, const auto&) {
    scene->getWorldNonConst()->removeObject(id);
  });
}

inline void remove_dropped_box(const planning_scene::PlanningScenePtr& changed,
                               moveit_msgs::msg::PlanningScene& diff, const std::string& id) {
  changed->getWorldNonConst()->removeObject(id);
  moveit_msgs::msg::CollisionObject remove;
  remove.id = id;
  remove.operation = moveit_msgs::msg::CollisionObject::REMOVE;
  diff.world.collision_objects.push_back(std::move(remove));
}

}  // namespace rebot_bt
