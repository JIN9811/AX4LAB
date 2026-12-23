#pragma once
#include <moveit/task_constructor/solvers/joint_interpolation.h>
#include <moveit/trajectory_processing/time_optimal_trajectory_generation.hpp>
#include <cmath>
namespace rebot_bt {
// Model-space finger feedback can straddle an end stop. Normalize only a
// planning snapshot within the operator's 0.1 mm repeatability allowance.
// Raw feedback, arm joints and authored goals are never changed here.
constexpr double gripper_start_tolerance_m = .0001;
inline void normalize_measured_gripper_start(moveit::core::RobotState& state) {
  const auto& model = state.getRobotModel();
  for (const char* name : {"left_gripper", "right_gripper", "gripper"}) {
    if (!model->hasJointModelGroup(name)) continue;
    const auto* group = model->getJointModelGroup(name);
    if (!group) continue;
    for (const auto* joint : group->getActiveJointModels()) {
      if (joint->getType() != moveit::core::JointModel::PRISMATIC) continue;
      for (const auto& variable : joint->getVariableNames()) {
        const auto& bounds = model->getVariableBounds(variable);
        const auto value = state.getVariablePosition(variable);
        if (!bounds.position_bounded_ || !std::isfinite(value)) continue;
        if (value < bounds.min_position_ && bounds.min_position_ - value <= gripper_start_tolerance_m + 1e-12)
          state.setVariablePosition(variable, bounds.min_position_);
        else if (value > bounds.max_position_ && value - bounds.max_position_ <= gripper_start_tolerance_m + 1e-12)
          state.setVariablePosition(variable, bounds.max_position_);
      }
    }
  }
  state.update();
}

inline auto gripper_planner() {
  auto planner=std::make_shared<moveit::task_constructor::solvers::JointInterpolationPlanner>();
  // Finger coordinates are metres. The default 0.001 change threshold drops
  // sub-millimetre open/restore moves and returns the start as the final goal.
  planner->setTimeParameterization(std::make_shared<trajectory_processing::TimeOptimalTrajectoryGeneration>(1e-6,.01,1e-8));
  return planner;
}
}
