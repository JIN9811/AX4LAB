#pragma once
#include "rebot_bt_console/planning_scene_factory.hpp"
#include <moveit/task_constructor/solvers/planner_interface.h>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <rclcpp/rclcpp.hpp>
#include <thread>
#include <vector>

namespace rebot_bt {
// One motion retains one complete context. Concurrent UI queries retain their
// own shared reference while the next motion replaces the cached context.
struct PlanningContext {
  ~PlanningContext();
  std::vector<rclcpp::Parameter> parameters;
  rclcpp::Node::SharedPtr node;
  // The model uses IK plugin allocators owned by its loader.
  robot_model_loader::RobotModelLoaderPtr model_loader;
  moveit::core::RobotModelConstPtr model;
  std::unique_ptr<PlanningSceneFactory> scenes;
  moveit::task_constructor::solvers::PlannerInterfacePtr pipeline;
  std::string fingerprint;
  std::unique_ptr<rclcpp::executors::SingleThreadedExecutor> feedback_executor;
  std::thread feedback_thread;
  std::atomic_bool feedback_stop{false};
};
bool planner_parameter_name(const std::string& name);
std::shared_ptr<PlanningContext> make_planning_context(
    const rclcpp::Node::SharedPtr& owner, const std::vector<rclcpp::Parameter>& parameters);
}  // namespace rebot_bt
