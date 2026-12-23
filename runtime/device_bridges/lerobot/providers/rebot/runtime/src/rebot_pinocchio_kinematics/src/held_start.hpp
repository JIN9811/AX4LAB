#pragma once
#include <moveit/robot_state/robot_state.hpp>
#include <map>
#include <cmath>
namespace held_start {
// A command seed must remain exactly the retained MIT target. Projecting it
// would erase the position error that supports load. Reject instead.
inline bool apply(moveit::core::RobotState& state,const moveit::core::JointModelGroup* group,
                  const std::map<std::string,double>& targets, bool validate_measured_proximity=true,
                  const char** reason=nullptr) {
  auto reject=[&](const char* message) { if(reason)*reason=message;return false; };
  auto candidate=state;
  for(const auto& name:group->getVariableNames()) {
    auto it=targets.find(name);if(it==targets.end() || !std::isfinite(it->second))return reject("missing or invalid joint");
    const auto& bound=state.getRobotModel()->getVariableBounds(name);
    if(bound.position_bounded_ && (it->second<bound.min_position_ || it->second>bound.max_position_))return reject("outside session bounds");
    if(validate_measured_proximity && std::abs(it->second-state.getVariablePosition(name))>.05)return reject("measured proximity exceeded");
    candidate.setVariablePosition(name,it->second);
  }
  state=candidate;state.update();return true;
}
}
