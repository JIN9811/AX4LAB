// Scoped home recovery. Retains the starting command, measurements, gains and
// live ACM; validates the full path after bounded inward numeric correction.
#include <moveit/planning_interface/planning_response_adapter.hpp>
#include <moveit/robot_state/conversions.hpp>
#include <moveit/robot_trajectory/robot_trajectory.hpp>
#include <pluginlib/class_list_macros.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include "home_contact_policy.hpp"
#include "parallel_contacts.hpp"
#include "recovery_bounds.hpp"
#include "transit_clearance.hpp"
#include <cmath>
#include <chrono>
#include <mutex>
namespace rebot_pinocchio_kinematics {
class HomeContactValidation : public planning_interface::PlanningResponseAdapter {
public:
  void initialize(const rclcpp::Node::SharedPtr& node,const std::string&) override {
    node_=node;
    transit_clearance::settings(node_);
    if(!node->has_parameter("planning_recovery_joint_names"))node->declare_parameter("planning_recovery_joint_names",std::vector<std::string>{});
    if(!node->has_parameter("planning_recovery_lower"))node->declare_parameter("planning_recovery_lower",std::vector<double>{});
    if(!node->has_parameter("planning_recovery_upper"))node->declare_parameter("planning_recovery_upper",std::vector<double>{});
    recovery_names_=node->get_parameter("planning_recovery_joint_names").as_string_array();
    recovery_lower_=node->get_parameter("planning_recovery_lower").as_double_array();
    recovery_upper_=node->get_parameter("planning_recovery_upper").as_double_array();
    if(recovery_names_.size()!=recovery_lower_.size() || recovery_names_.size()!=recovery_upper_.size())
      throw std::runtime_error("Incomplete recovery bounds");
    if(!node->has_parameter("planning_physical_execution"))node->declare_parameter("planning_physical_execution",false);
    physical_=node->get_parameter("planning_physical_execution").as_bool();
    if(!node->has_parameter("planning_home_contact_tolerance_m"))
      node->declare_parameter("planning_home_contact_tolerance_m",home_contact::INITIAL_OVERLAP_TOLERANCE_M);
    home_tolerance_=node->get_parameter("planning_home_contact_tolerance_m").as_double();
    if(!std::isfinite(home_tolerance_) || home_tolerance_<0. || home_tolerance_>home_contact::INITIAL_OVERLAP_TOLERANCE_M)
      throw std::runtime_error("Home contact tolerance must be between 0 and 0.003 m");
    if(physical_) {
      // Planning services may occupy the default group for much longer than
      // the freshness window. Keep feedback live throughout that computation.
      feedback_group_=node->create_callback_group(rclcpp::CallbackGroupType::Reentrant);
      rclcpp::SubscriptionOptions options;options.callback_group=feedback_group_;
      measured_sub_=node->create_subscription<sensor_msgs::msg::JointState>("/hardware/joint_states",10,
        [this](sensor_msgs::msg::JointState::ConstSharedPtr msg){cache(*msg,measured_);},options);
      held_sub_=node->create_subscription<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10,
        [this](sensor_msgs::msg::JointState::ConstSharedPtr msg){cache(*msg,held_);},options);
    }
  }
  std::string getDescription() const override {return "HomeContactValidation";}
  void adapt(const planning_scene::PlanningSceneConstPtr& scene,
             const planning_interface::MotionPlanRequest& req,
             planning_interface::MotionPlanResponse& res) const override {
    using Error=moveit_msgs::msg::MoveItErrorCodes;
    if(res.error_code.val!=Error::SUCCESS)return;
    auto reject=[&](const char* reason){res.error_code=Error::INVALID_MOTION_PLAN;res.trajectory.reset();
      RCLCPP_ERROR(rclcpp::get_logger("home_contact_validation"),"Rejected path: %s",reason);};
    if(!res.trajectory || res.trajectory->empty()){reject("empty trajectory");return;}
    auto checked=scene->diff();
    for(auto side:{std::string("left"),std::string("right")})
      checked->getAllowedCollisionMatrixNonConst().setEntry(side+"_link2",side+"_link5",false);
    auto initial=scene->getCurrentState();
    moveit::core::robotStateMsgToRobotState(scene->getTransforms(),req.start_state,initial);
    for(const auto& name:initial.getVariableNames())
      if(!std::isfinite(initial.getVariablePosition(name))){reject("nonfinite initial state");return;}
    initial.update();
    const auto contacts=home_contact::depths(*checked,initial);
    bool held_escape=false;
    for(const auto& [pair,depth]:contacts) {
      if(!home_contact::known(pair) || !std::isfinite(depth) || depth<0.){reject("unknown initial collision");return;}
      held_escape|=depth>home_tolerance_;
    }
    const auto* group=scene->getRobotModel()->getJointModelGroup(req.group_name);
    if(!group){reject("unknown group");return;}
    const auto& names=group->getVariableNames();
    std::unique_ptr<transit_clearance::Policy> clearance;
    try {clearance=std::make_unique<transit_clearance::Policy>(scene,req,transit_clearance::settings(node_));}
    catch(const std::exception& e){RCLCPP_ERROR(node_->get_logger(),"%s",e.what());reject("invalid transit clearance request");return;}
    if(held_escape && !verifiedHeldStart(*checked,initial,names)) {
      reject("HOLD overlap lacks fresh collision-free measured evidence or a consistent planning start");return;
    }
    const auto* trajectory_group=res.trajectory->getGroup();
    if(!trajectory_group || trajectory_group->getVariableNames()!=names){reject("trajectory group mismatch");return;}
    const auto& first=res.trajectory->getFirstWayPoint();
    for(const auto& name:names)
      if(!std::isfinite(first.getVariablePosition(name)) ||
         std::abs(first.getVariablePosition(name)-initial.getVariablePosition(name))>1e-6){reject("first waypoint differs from retained start");return;}
    auto previous=initial;auto last_checked=initial;size_t checked_samples=0;
    auto escape_envelope=contacts;
    std::vector<std::vector<double>> collision_samples;
    std::vector<size_t> sample_waypoints;
    for(size_t i=0;i<res.trajectory->getWayPointCount();++i) {
      auto& next=*res.trajectory->getWayPointPtr(i);
      // TOTG can introduce tiny reversals at a recovery limit. Snap them back
      // to the preceding command/official limit before collision validation.
      // Larger excursions still fail, and corrections cannot accumulate drift.
      for(size_t j=0;i>0 && j<recovery_names_.size();++j) {
        const auto& name=recovery_names_[j];
        if(std::find(names.begin(),names.end(),name)==names.end())continue;
        const double value=next.getVariablePosition(name);double corrected;
        if(!recovery_bounds::correct(previous.getVariablePosition(name),value,recovery_lower_[j],recovery_upper_[j],corrected)) {
          RCLCPP_ERROR(rclcpp::get_logger("home_contact_validation"),
            "recovery joint %s: previous %.12f, next %.12f, official bounds [%.12f, %.12f], waypoint %zu/%zu, final %.12f",
            name.c_str(),previous.getVariablePosition(name),value,recovery_lower_[j],recovery_upper_[j],i,
            res.trajectory->getWayPointCount()-1,res.trajectory->getLastWayPoint().getVariablePosition(name));
          reject("recovery bound excursion exceeds numeric correction");return;
        }
        if(corrected!=value) {
          next.setVariablePosition(name,corrected);
          if(next.hasVelocities())next.setVariableVelocity(name,0.);
          if(next.hasAccelerations())next.setVariableAcceleration(name,0.);
        }
      }
      double max_delta=0.;
      for(const auto& name:names) {
        double value=next.getVariablePosition(name);
        if(!std::isfinite(value)){reject("nonfinite waypoint");return;}
        max_delta=std::max(max_delta,std::abs(value-previous.getVariablePosition(name)));
      }
      if(max_delta>20.){reject("invalid segment span");return;}
      const size_t steps=std::max<size_t>(1,std::ceil(max_delta/.002));
      if((checked_samples+=steps)>100000){reject("path validation budget exceeded");return;}
      for(size_t step=1;step<=steps;++step) {
        auto sample=initial;
        for(const auto& name:names) {
          double a=previous.getVariablePosition(name),b=next.getVariablePosition(name);
          sample.setVariablePosition(name,a+(b-a)*double(step)/steps);
        }
        sample.update();
        for(size_t j=0;j<recovery_names_.size();++j) {
          const auto& name=recovery_names_[j];
          if(!recovery_bounds::allowed(last_checked.getVariablePosition(name),sample.getVariablePosition(name),recovery_lower_[j],recovery_upper_[j])) {
            RCLCPP_ERROR(rclcpp::get_logger("home_contact_validation"),
              "recovery joint %s: previous %.12f, next %.12f, official bounds [%.12f, %.12f], waypoint %zu",name.c_str(),
              last_checked.getVariablePosition(name),sample.getVariablePosition(name),recovery_lower_[j],recovery_upper_[j],i);
            reject("joint moves farther outside recovery bounds");return;
          }
        }
        last_checked=sample;
        if(!sample.satisfiesBounds(group,1e-6)){reject("waypoint outside session bounds");return;}
        if(!clearance->valid(sample)){reject("transit clearance violated after time parameterization");return;}
        std::vector<double> positions;
        positions.reserve(names.size());
        for(const auto& name:names)positions.push_back(sample.getVariablePosition(name));
        collision_samples.push_back(std::move(positions));
        sample_waypoints.push_back(i);
      }
      previous=next;
    }
    // Every original sample is checked. Geometry queries are independent, but
    // shrinking held-contact allowances must still be folded in path order.
    std::vector<home_contact::Depths> sample_depths;
    try {
      sample_depths=home_contact::sampleContacts(checked,initial,names,collision_samples,20,
          [&contacts](const auto& depths){return home_contact::allowed(contacts,depths);});
    } catch(const std::exception& error) {
      RCLCPP_ERROR(node_->get_logger(),"Contact validation worker failed: %s",error.what());
      reject("collision sample evaluation failed");return;
    } catch(...) {
      reject("collision sample evaluation failed");return;
    }
    for(size_t index=0;index<sample_depths.size();++index) {
      const auto& depths=sample_depths[index];
      if(!home_contact::allowed(held_escape?escape_envelope:contacts,depths)) {
        for(const auto& [pair,depth]:depths) {
          auto old=(held_escape?escape_envelope:contacts).find(pair);
          RCLCPP_ERROR(rclcpp::get_logger("home_contact_validation"),"contact %s/%s: %.9f m; preceding allowance %.9f m; waypoint %zu",pair.first.c_str(),pair.second.c_str(),depth,old==(held_escape?escape_envelope:contacts).end()?-1.:old->second,sample_waypoints[index]);
        }
        reject("new/deepening collision or re-entry after separating");return;
      }
      if(held_escape) {
        // A retained-command-only contact may only shrink until it clears.
        for(auto it=escape_envelope.begin();it!=escape_envelope.end();) {
          auto found=depths.find(it->first);
          if(found==depths.end())it=escape_envelope.erase(it);
          else {it->second=std::min(it->second,found->second);++it;}
        }
      }
    }

    if(held_escape) {
      bool moved_arm=false;
      for(const auto& side:{std::string("left"),std::string("right")}) {
        if(std::find(names.begin(),names.end(),side+"_joint2")==names.end())continue;
        moved_arm=true;
        if(escape_envelope.count({side+"_link2",side+"_link5"})) {
          reject("moving arm must finish clear of held-start contact");return;
        }
      }
      if(!moved_arm){reject("held overlap recovery is arm-only");return;}
    }
  }
private:
  struct Snapshot {
    std::map<std::string,double> positions;
    double source_stamp=0.;
    std::chrono::steady_clock::time_point received{};
  };
  void cache(const sensor_msgs::msg::JointState& msg,Snapshot& snapshot) {
    std::lock_guard<std::mutex> lock(mutex_);snapshot=Snapshot{};
    const double age=(node_->now()-rclcpp::Time(msg.header.stamp)).seconds();
    if(age<0. || age>.1 || msg.name.size()!=msg.position.size())return;
    for(size_t i=0;i<msg.name.size();++i) {
      if(!std::isfinite(msg.position[i]) || !snapshot.positions.emplace(msg.name[i],msg.position[i]).second) {
        snapshot=Snapshot{};return;
      }
    }
    snapshot.source_stamp=rclcpp::Time(msg.header.stamp).seconds();snapshot.received=std::chrono::steady_clock::now();
  }
  bool verifiedHeldStart(const planning_scene::PlanningScene& scene,const moveit::core::RobotState& initial,
                         const std::vector<std::string>& planned_names) const {
    if(!physical_)return false;
    std::lock_guard<std::mutex> lock(mutex_);
    for(const auto* snapshot:{&measured_,&held_}) {
      const double source_age=node_->now().seconds()-snapshot->source_stamp;
      const double receive_age=std::chrono::duration<double>(std::chrono::steady_clock::now()-snapshot->received).count();
      if(snapshot->positions.empty() || source_age<0. || source_age>.1 || receive_age>.1)return false;
    }
    auto measured=initial;
    constexpr double one_degree=0.017453292519943295;
    for(const auto& side:{std::string("left"),std::string("right")}) {
      for(int i=1;i<=6;++i) {
        const auto name=side+"_joint"+std::to_string(i);
        const auto actual=measured_.positions.find(name),command=held_.positions.find(name);
        if(actual==measured_.positions.end() || command==held_.positions.end())return false;
        const double start=initial.getVariablePosition(name);
        const bool planned=std::find(planned_names.begin(),planned_names.end(),name)!=planned_names.end();
        // MeasuredStartBounds substitutes HOLD only for the requested group.
        // Inactive joints retain measured positions, not their supporting MIT targets.
        if(!std::isfinite(start) || (planned && std::abs(start-command->second)>1e-6) ||
           std::abs(start-actual->second)>one_degree ||
           std::abs(command->second-actual->second)>one_degree)return false;
        measured.setVariablePosition(name,actual->second);
      }
      for(int i=1;i<=2;++i) {
        const auto name=side+"_gripper_joint"+std::to_string(i);auto actual=measured_.positions.find(name);
        const double start=initial.getVariablePosition(name);
        if(actual==measured_.positions.end() || !std::isfinite(start) || std::abs(start-actual->second)>.0001)return false;
        measured.setVariablePosition(name,actual->second);
      }
    }
    measured.update();
    // Use actual geometry instead of assuming a particular folded joint angle.
    // The caller still requires known contacts, shrinking above the home gap,
    // no contact re-entry, and a clear final state for the moving arm.
    return home_contact::depths(scene,measured).empty();
  }
  bool physical_=false;
  double home_tolerance_=home_contact::INITIAL_OVERLAP_TOLERANCE_M;
  rclcpp::Node::SharedPtr node_;
  rclcpp::CallbackGroup::SharedPtr feedback_group_;
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr measured_sub_,held_sub_;
  mutable std::mutex mutex_;
  Snapshot measured_,held_;
  std::vector<std::string> recovery_names_;
  std::vector<double> recovery_lower_,recovery_upper_;
};
}
PLUGINLIB_EXPORT_CLASS(rebot_pinocchio_kinematics::HomeContactValidation,planning_interface::PlanningResponseAdapter)
