#pragma once
#include "rebot_bt_console/validation.hpp"
#include <moveit/planning_scene/planning_scene.hpp>
#include <trajectory_msgs/msg/joint_trajectory.hpp>
#include <moveit/trajectory_processing/time_optimal_trajectory_generation.hpp>
#include <rclcpp/duration.hpp>
#include <atomic>

namespace rebot_bt {
// Merger calls its time parameterizer with (1, 1) after combining the child
// trajectories. Apply the leaf's scaling to the actual combined path.
class MergeTiming final : public trajectory_processing::TimeOptimalTrajectoryGeneration {
public:
  MergeTiming(double velocity,double acceleration):velocity_(velocity),acceleration_(acceleration){}
  bool computeTimeStamps(robot_trajectory::RobotTrajectory& path,double velocity,double acceleration) const override {
    return TimeOptimalTrajectoryGeneration::computeTimeStamps(path,velocity*velocity_,acceleration*acceleration_);
  }
private:
  const double velocity_,acceleration_;
};

inline void check_keepout_clearance(const planning_scene::PlanningScene& keepouts,
                                    const moveit::core::RobotState& state) {
  collision_detection::CollisionResult result;
  // Empty group and no ACM: every robot link and attached tool must clear every box.
  keepouts.getCollisionEnv()->checkRobotCollision(collision_detection::CollisionRequest{}, result, state);
  require(!result.collision, "Robot or attached geometry intersects an MTC keepout box");
}

// Recheck the final, retimed path. For Merger this is the first trajectory
// containing both moving arms together. For grasp it is the Cartesian segment.
inline void validate_arm_path(const planning_scene::PlanningScenePtr& scene,
                              const trajectory_msgs::msg::JointTrajectory& path,
                              const std::string& group_name,const std::atomic_bool& stop,
                              const planning_scene::PlanningSceneConstPtr& keepouts = {}) {
  const auto& model=scene->getRobotModel();
  const auto* group=model->getJointModelGroup(group_name);
  const auto& names=group->getVariableNames();
  require(path.joint_names.size()==names.size() &&
          std::set<std::string>(path.joint_names.begin(),path.joint_names.end())==std::set<std::string>(names.begin(),names.end()),
          "Planned path joints differ from the selected arm group");
  require(!path.points.empty(),"Planned path is empty");
  auto previous=scene->getCurrentState(),next=previous,sample=previous;
  int64_t previous_ns=-1;
  for(const auto& point:path.points) {
    if(stop)return;
    const auto ns=rclcpp::Duration(point.time_from_start).nanoseconds();
    require(ns>previous_ns && point.positions.size()==names.size(),"Planned path has invalid timing or positions");
    size_t steps=1;
    for(size_t j=0;j<path.joint_names.size();++j) {
      const auto& joint=path.joint_names[j];
      const auto& bounds=model->getVariableBounds(joint);
      const auto value=point.positions[j];
      require(std::isfinite(value) && (!bounds.position_bounded_ || (value>=bounds.min_position_ && value<=bounds.max_position_)),
              "Planned path exceeds joint bounds: "+joint);
      if(previous_ns>=0) {
        const auto resolution=model->getJointOfVariable(joint)->getType()==moveit::core::JointModel::PRISMATIC?.002:.01;
        steps=std::max(steps,static_cast<size_t>(std::ceil(std::abs(value-previous.getVariablePosition(joint))/resolution)));
      }
      next.setVariablePosition(joint,value);
    }
    for(size_t i=1;i<=steps;++i) {
      if(stop)return;
      previous.interpolate(next,static_cast<double>(i)/steps,sample);
      sample.update();
      if(keepouts)check_keepout_clearance(*keepouts,sample);
      require(!scene->isStateColliding(sample,group_name),"Collision on final "+group_name+" trajectory");
    }
    previous=next;
    previous_ns=ns;
  }
}
}  // namespace rebot_bt
