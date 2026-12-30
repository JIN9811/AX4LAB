#include "rebot_bt_console/tray_release.hpp"
#include <moveit/task_constructor/stages/fixed_state.h>
#include <moveit/task_constructor/task.h>
#include <srdfdom/model.h>
#include <urdf_parser/urdf_parser.h>
#include <rclcpp/rclcpp.hpp>
#include <iostream>

namespace mtc = moveit::task_constructor;
using namespace rebot_bt;
using K = NativeStageKind;

void check(bool ok, const std::string& label) {
  if (!ok) throw std::runtime_error(label);
  std::cout << "PASS " << label << std::endl;
}

int main(int argc, char** argv) {
  rclcpp::init(argc, argv);
  const std::string id = "grasp_search_specimen";
  for (std::string arm : {"left", "right"}) {
    struct Transfer { std::string operation, source, destination, transfer_arm, state; };
    Transfer transfer{"run", "utm_platen", "held_home", arm, arm == "left" ? "TR" : "TR_R"};
    NativeMtcSpec spec;
    spec.group = arm + "_arm";
    spec.stages = {{K::FixedState}, {K::MoveTo}, {K::ModifyPlanningScene}, {K::MoveTo}};
    spec.stages[0].target = "current";
    spec.stages[1].group = arm + "_gripper";
    spec.stages[1].target = "open";
    auto& detach = spec.stages[2];
    detach.operation = "detach";
    detach.link = arm + "_tcp";
    detach.object = id;
    spec.stages[3].target = "home";
    check(tray_release(spec, tray_destination(transfer)), arm + " tray release independent of task ID");
    check(!tray_release(spec, ""), "no transfer handoff");
    detach.object = "fixture";
    check(!tray_release(spec, tray_destination(transfer)), "other objects preserved");
    transfer.state = "table";
    check(tray_destination(transfer).empty(), "support placement");
    transfer.state = arm == "left" ? "TR_R" : "TR";
    check(tray_destination(transfer).empty(), "wrong arm");
  }

  auto urdf = urdf::parseURDF(R"(<robot name="tray"><link name="base"/><link name="left_tcp">
    <collision><geometry><sphere radius="0.01"/></geometry></collision></link>
    <joint name="slide" type="prismatic"><parent link="base"/><child link="left_tcp"/>
      <axis xyz="1 0 0"/><limit lower="-2" upper="2" effort="10" velocity="1"/>
    </joint></robot>)");
  auto srdf = std::make_shared<srdf::Model>();
  srdf->initString(*urdf, "<robot name='tray'><group name='left_arm'><joint name='slide'/></group></robot>");
  auto model = std::make_shared<moveit::core::RobotModel>(urdf, srdf);
  auto scene = std::make_shared<planning_scene::PlanningScene>(model);
  moveit_msgs::msg::CollisionObject object;
  object.id = "fixture";
  object.header.frame_id = "base";
  object.operation = object.ADD;
  object.primitives.resize(1);
  object.primitives[0].type = shape_msgs::msg::SolidPrimitive::BOX;
  object.primitives[0].dimensions = {.05, .05, .05};
  object.primitive_poses.resize(1);
  object.primitive_poses[0].orientation.w = 1.;
  object.primitive_poses[0].position.x = 1.;
  check(scene->processCollisionObjectMsg(object), "add fixture");
  moveit_msgs::msg::AttachedCollisionObject body;
  body.object = object;
  body.object.header.frame_id = body.link_name = "left_tcp";
  body.object.primitive_poses[0].position.x = .05;
  body.object.id = id;
  check(scene->processAttachedCollisionObjectMsg(body), "attach specimen");
  NativeStageSpec edit{K::ModifyPlanningScene};
  edit.link = body.link_name;
  edit.object = id;
  for (bool drop : {false, true}) {
    mtc::Task task;
    task.setRobotModel(model);
    task.add(std::make_unique<mtc::stages::FixedState>("open fingers", scene));
    auto release = std::make_unique<mtc::stages::ModifyPlanningScene>("release");
    detach_specimen(*release, edit, drop);
    task.add(std::move(release));
    check(task.plan(1) && !task.solutions().empty(), "native detach solution");
    const auto end = task.solutions().front()->end()->scene();
    check(end->getWorld()->hasObject(id) == !drop && !end->getCurrentState().hasAttachedBody(id) &&
          end->getWorld()->hasObject("fixture"), drop ? "tray clears phantom" : "placement keeps specimen");
    // A 0.15 mm overlap with the suspended box reproduces the rejected exit.
    auto sample = end->getCurrentState();
    sample.setVariablePosition("slide", .01515);
    sample.update();
    check(end->isStateColliding(sample, "left_arm") == !drop,
          drop ? "release clears 0.15 mm phantom interference" : "ordinary placement still blocks interference");
    sample.setVariablePosition("slide", 1.);
    sample.update();
    check(end->isStateColliding(sample, "left_arm"), "fixture still blocks HOME");
  }
  auto planned = scene->diff();
  moveit_msgs::msg::AttachedCollisionObject release;
  release.link_name = body.link_name;
  release.object.id = id;
  release.object.operation = object.REMOVE;
  check(planned->processAttachedCollisionObjectMsg(release), "model release");
  moveit_msgs::msg::PlanningScene message;
  message.is_diff = message.robot_state.is_diff = true;
  moveit_msgs::msg::PlanningScene native_diff;
  planned->getPlanningSceneDiffMsg(native_diff);
  for (auto object : native_diff.robot_state.attached_collision_objects)
    if (object.object.id == id) {
      object.link_name = body.link_name;
      message.robot_state.attached_collision_objects.push_back(std::move(object));
    }
  check(message.robot_state.attached_collision_objects.size() == 1 &&
        message.robot_state.attached_collision_objects.front().object.operation == object.REMOVE,
        "native diff contains the expected release");
  remove_dropped_box(planned, message, id);
  auto live = scene->diff();
  check(live->setPlanningSceneDiffMsg(message), "apply live release diff");
  check(!live->getWorld()->hasObject(id) && !live->getCurrentState().hasAttachedBody(id) &&
        live->getWorld()->hasObject("fixture"), "live scene matches planned tray release");
  check(scene->getCurrentState().hasAttachedBody(id), "parent is untouched");
  rclcpp::shutdown();
}
