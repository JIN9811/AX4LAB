// Physical arm plans start at the fresh, exact retained command. Never project that command.
#include <moveit/planning_interface/planning_request_adapter.hpp>
#include <moveit/robot_state/conversions.hpp>
#include <pluginlib/class_list_macros.hpp>
#include <algorithm>
#include <cmath>
#include <sensor_msgs/msg/joint_state.hpp>
#include <mutex>
#include <chrono>
#include "held_start.hpp"

namespace rebot_pinocchio_kinematics {
class MeasuredStartBounds : public planning_interface::PlanningRequestAdapter {
public:
  void initialize(const rclcpp::Node::SharedPtr& node, const std::string&) override {
    node_=node;
    if(!node->has_parameter("planning_hold_start"))node->declare_parameter("planning_hold_start",false);
    use_held_=node->get_parameter("planning_hold_start").as_bool();
    if(!node->has_parameter("planning_physical_execution"))node->declare_parameter("planning_physical_execution",false);
    command_guard_=node->get_parameter("planning_physical_execution").as_bool();
    for (const auto* key : {"planning_recovery_joint_names", "planning_recovery_lower", "planning_recovery_upper"}) {
      if (node->has_parameter(key)) continue;
      if (std::string(key)=="planning_recovery_joint_names") node->declare_parameter(key,std::vector<std::string>{});
      else node->declare_parameter(key,std::vector<double>{});
    }
    recovery_names_=node->get_parameter("planning_recovery_joint_names").as_string_array();
    recovery_lower_=node->get_parameter("planning_recovery_lower").as_double_array();
    recovery_upper_=node->get_parameter("planning_recovery_upper").as_double_array();
    if(recovery_names_.size()!=recovery_lower_.size() || recovery_names_.size()!=recovery_upper_.size())
      throw std::runtime_error("Incomplete recovery bounds");
    if(use_held_) {
      // Services on MoveGroup's default group may block for longer than the
      // freshness window. Keep this stream independent but serialize its own
      // callbacks. An old queued command must never displace the newest one.
      hold_group_=node->create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
      rclcpp::SubscriptionOptions options;
      options.callback_group=hold_group_;
      sub_=node->create_subscription<Frame>("/hardware/accepted_targets",rclcpp::QoS(1),
        [stream=stream_,clock=node->get_clock()](Frame::ConstSharedPtr msg) {
          const auto now=Clock::now();
          const auto& stamp=msg->header.stamp;
          const bool valid=stamp.sec>=0 && stamp.nanosec<1000000000u;
          const double age=valid ? (clock->now()-rclcpp::Time(stamp,clock->get_clock_type())).seconds() : -1.;
          std::lock_guard<std::mutex> lock(stream->mutex);
          // Replace even on bad data; never silently reuse a prior good frame.
          stream->latest={msg,now,age};
        },options);
    }
  }
  std::string getDescription() const override { return "MeasuredStartBounds"; }
  moveit::core::MoveItErrorCode adapt(const planning_scene::PlanningSceneConstPtr& scene,
                                     planning_interface::MotionPlanRequest& req) const override {
    using Error=moveit_msgs::msg::MoveItErrorCodes;
    moveit::core::RobotState state=scene->getCurrentState();
    moveit::core::robotStateMsgToRobotState(scene->getTransforms(),req.start_state,state);
    const auto* group=scene->getRobotModel()->getJointModelGroup(req.group_name);
    if(!group)return moveit::core::MoveItErrorCode(Error::INVALID_GROUP_NAME);
    const auto measured=state;
    auto constrainGoals=[&](bool retained_start) {
      for(auto& goal:req.goal_constraints) for(auto& joint:goal.joint_constraints)
        for(size_t i=0;i<recovery_names_.size();++i) {
          if(joint.joint_name!=recovery_names_[i])continue;
          const double lo=recovery_lower_[i],hi=recovery_upper_[i];
          const double held=state.getVariablePosition(joint.joint_name);
          const double actual=measured.getVariablePosition(joint.joint_name);
          const double recovery_lo=std::min(lo,held),recovery_hi=std::max(hi,held);
          // RViz's unchanged joint goal is measured q, while physical plans
          // start at retained MIT q. Keep an idle recovery joint at its command
          // instead of asking it to reproduce outward tracking error. Explicit
          // changed goals and the retained start itself are never projected.
          if(retained_start && (joint.position<recovery_lo || joint.position>recovery_hi) &&
             std::abs(joint.position-actual)<=1e-4 && std::abs(actual-held)<=.05)
            joint.position=held;
          double lower=lo,upper=hi;
          if(retained_start && (joint.position<lo || joint.position>hi)) {
            lower=recovery_lo;upper=recovery_hi;
          }
          if(joint.position>=lower && joint.position<=upper) {
            joint.tolerance_below=std::min(joint.tolerance_below,joint.position-lower);
            joint.tolerance_above=std::min(joint.tolerance_above,upper-joint.position);
          }
        }
    };
    // Finger trajectories start from measured opening. Accepted arm HOLD
    // messages contain a motor angle, not the two prismatic finger variables.
    const bool gripper = req.group_name == "left_gripper" || req.group_name == "right_gripper";
    if(use_held_ && !gripper) {
      Sample sample;
      {
        std::lock_guard<std::mutex> lock(stream_->mutex);
        sample=stream_->latest;
      }
      const auto& msg=sample.frame;
      const double elapsed=msg ? std::chrono::duration<double>(Clock::now()-sample.received).count() : -1.;
      double age=sample.age_on_receipt;
      auto refuse=[&](const char* reason) {
        RCLCPP_ERROR(rclcpp::get_logger("measured_start_bounds"),
          "Cannot plan from exact HOLD: %s; group=%s source_ms=%.3f receipt_ms=%.3f; preserving HOLD, no projection",
          reason,req.group_name.c_str(),age*1000.,elapsed*1000.);
        return moveit::core::MoveItErrorCode(Error::START_STATE_INVALID);
      };
      if(!msg) return refuse("no command received");
      if(age<0. || age>.1) return refuse("invalid or stale stamp at receipt");
      age=(node_->now()-rclcpp::Time(msg->header.stamp,node_->get_clock()->get_clock_type())).seconds();
      if(age<0. || age>.1 || elapsed>.1) return refuse("stale command at planning");
      if(msg->name.empty() || msg->name.size()!=msg->position.size()) return refuse("invalid frame length");
      std::map<std::string,double> targets;
      for(size_t i=0;i<msg->name.size();++i) {
        if(!std::isfinite(msg->position[i])) return refuse("non-finite command");
        if(!targets.emplace(msg->name[i],msg->position[i]).second) return refuse("duplicate joint");
      }
      const char* reason=nullptr;
      if(!held_start::apply(state,group,targets,!command_guard_,&reason)) return refuse(reason);
      constrainGoals(true);
      moveit::core::robotStateToRobotStateMsg(state,req.start_state);
      return moveit::core::MoveItErrorCode(Error::SUCCESS);
    }
    bool changed=false;
    for(const auto* joint:group->getActiveJointModels()) {
      const auto& names=joint->getVariableNames();const auto& bounds=joint->getVariableBounds();
      for(size_t i=0;i<names.size();++i) {
        const double q=state.getVariablePosition(names[i]);
        if(!std::isfinite(q))return moveit::core::MoveItErrorCode(Error::START_STATE_INVALID);
        if(!bounds[i].position_bounded_)continue;
        const double projected=std::clamp(q,bounds[i].min_position_,bounds[i].max_position_);
        // Encoder noise at a jaw end stop can put the measured opening just
        // outside the rail. Project up to 0.05 mm on gripper-only requests.
        double tolerance=1e-9;
        if(joint->getType()==moveit::core::JointModel::REVOLUTE)tolerance=.05;
        if(gripper && joint->getType()==moveit::core::JointModel::PRISMATIC)tolerance=.00005;
        if(std::abs(projected-q)>tolerance)return moveit::core::MoveItErrorCode(Error::START_STATE_INVALID);
        if(projected!=q){state.setVariablePosition(names[i],projected);changed=true;}
      }
    }
    constrainGoals(false);
    if(changed) {
      state.update();moveit::core::robotStateToRobotStateMsg(state,req.start_state);
      RCLCPP_WARN(rclcpp::get_logger("measured_start_bounds"),
                  "Projected small start-state overrun for %s; measured state unchanged",req.group_name.c_str());
    }
    return moveit::core::MoveItErrorCode(Error::SUCCESS);
  }
private:
  bool use_held_=false,command_guard_=false;
  rclcpp::Node::SharedPtr node_;
  using Frame=sensor_msgs::msg::JointState;
  using Clock=std::chrono::steady_clock;
  struct Sample {
    Frame::ConstSharedPtr frame;
    Clock::time_point received{};
    double age_on_receipt=-1.;
  };
  struct Stream {
    std::mutex mutex;
    Sample latest;
  };
  const std::shared_ptr<Stream> stream_=std::make_shared<Stream>();
  rclcpp::CallbackGroup::SharedPtr hold_group_;
  rclcpp::Subscription<Frame>::SharedPtr sub_;
  std::vector<std::string> recovery_names_;
  std::vector<double> recovery_lower_,recovery_upper_;
};
}
PLUGINLIB_EXPORT_CLASS(rebot_pinocchio_kinematics::MeasuredStartBounds, planning_interface::PlanningRequestAdapter)
