#pragma once
#include <moveit/planning_interface/planning_interface.hpp>
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/robot_state/conversions.hpp>
#include <moveit/kinematic_constraints/kinematic_constraint.hpp>
#include <rclcpp/rclcpp.hpp>
#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <functional>
#include "goal_region_distance.hpp"

// Additional request-local separation, never a replacement for collision checks.
namespace transit_clearance {
struct Settings {
  double margin=0., radians=.15, meters=.05;
  void validate() const {
    if(!std::isfinite(margin)||margin<0.||margin>.1||
       !std::isfinite(radians)||radians<=0.||!std::isfinite(meters)||meters<=0.)
      throw std::invalid_argument("Invalid transit clearance or endpoint transition");
  }
};
inline Settings settings(const rclcpp::Node::SharedPtr& node) {
  auto get=[&](const char* name,double value){
    if(!node->has_parameter(name))node->declare_parameter(name,value);
    return node->get_parameter(name).as_double();
  };
  Settings result{get("planning_transit_clearance_m",0.),get("planning_clearance_transition_rad",.15),
                  get("planning_clearance_transition_m",.05)};
  result.validate();return result;
}
inline std::string side(const std::string& name) {
  for(const auto& value:{std::string("left"),std::string("right")})
    if(name.rfind(value+"_",0)==0)return value;
  return {};
}
class Policy {
public:
  Policy(const planning_scene::PlanningSceneConstPtr& scene,
         const planning_interface::MotionPlanRequest& request,Settings config)
    :scene_(scene),start_(scene->getCurrentState()),config_(config),group_(request.group_name),
     self_acm_(scene->getAllowedCollisionMatrix()) {
    config_.validate();
    active_=config_.margin>0. && (group_=="left_arm"||group_=="right_arm"||group_=="both_arms");
    if(!active_)return;
    const auto model=scene_->getRobotModel();const auto* group=model->getJointModelGroup(group_);
    if(!group)throw std::invalid_argument("Clearance planning group is absent");
    moveit::core::robotStateMsgToRobotState(scene->getTransforms(),request.start_state,start_);start_.update();
    for(const auto* joint:group->getActiveJointModels())for(const auto& name:joint->getVariableNames()) {
      names_.push_back(name);scales_.push_back(joint->getType()==moveit::core::JointModel::PRISMATIC?config_.meters:config_.radians);
      if(!std::isfinite(start_.getVariablePosition(name)))throw std::invalid_argument("Nonfinite clearance start");
    }
    // The extra self-distance rule covers opposite arms/workcell only. Normal
    // self-collision and known home-overlap checks still run independently.
    std::map<std::string,std::string> owners;
    for(const auto& name:model->getLinkModelNames())owners[name]=side(name);
    std::vector<const moveit::core::AttachedBody*> bodies;start_.getAttachedBodies(bodies);
    for(const auto* body:bodies)owners[body->getName()]=side(body->getAttachedLinkName());
    for(const auto& a:owners)for(const auto& b:owners)
      if(!a.second.empty()&&a.second==b.second)self_acm_.setEntry(a.first,b.first,true);
    for(const auto& goal:request.goal_constraints) {
      std::vector<Component> components;
      for(auto c:goal.joint_constraints) {
        validateGoal(c);
        const auto* joint=model->getJointModel(c.joint_name);
        if(!joint)throw std::invalid_argument("Unknown clearance goal joint");
        c.weight=1.;auto constraint=std::make_shared<kinematic_constraints::JointConstraint>(model);
        if(!constraint->configure(c))throw std::invalid_argument("Invalid clearance joint goal");
        components.push_back({[constraint](const auto& state){return goalDistance(*constraint,state);},joint->getType()==moveit::core::JointModel::PRISMATIC?config_.meters:config_.radians});
      }
      for(auto c:goal.position_constraints) {
        validateGoal(c);
        c.weight=1.;auto constraint=std::make_shared<kinematic_constraints::PositionConstraint>(model);
        if(!constraint->configure(c,scene_->getTransforms()))throw std::invalid_argument("Invalid clearance position goal");
        validateRegions(*constraint);
        components.push_back({[constraint](const auto& state){return goalDistance(*constraint,state);},config_.meters});
      }
      for(auto c:goal.orientation_constraints) {
        validateGoal(c);
        c.weight=1.;auto constraint=std::make_shared<kinematic_constraints::OrientationConstraint>(model);
        if(!constraint->configure(c,scene_->getTransforms()))throw std::invalid_argument("Invalid clearance orientation goal");
        components.push_back({[constraint](const auto& state){return goalDistance(*constraint,state);},config_.radians});
      }
      if(components.empty()||!goal.visibility_constraints.empty())
        throw std::invalid_argument("Transit clearance requires joint/position/orientation goals");
      goals_.push_back(std::move(components));
    }
    if(goals_.empty())throw std::invalid_argument("Transit clearance requires a goal");
  }
  double required(const moveit::core::RobotState& state) const {
    if(!active_)return 0.;
    double start_distance=0.;
    for(size_t i=0;i<names_.size();++i) {
      const double q=state.getVariablePosition(names_[i]);
      if(!std::isfinite(q))return std::numeric_limits<double>::infinity();
      start_distance=std::max(start_distance,std::abs(q-start_.getVariablePosition(names_[i]))/scales_[i]);
    }
    double end_distance=std::numeric_limits<double>::infinity();
    for(const auto& goal:goals_) {
      double distance=0.;
      for(const auto& part:goal) {
        const double gap=part.distance(state);
        if(!std::isfinite(gap))return std::numeric_limits<double>::infinity();
        distance=std::max(distance,gap/part.scale);
      }
      end_distance=std::min(end_distance,distance);
    }
    const double t=std::clamp(std::min(start_distance,end_distance),0.,1.);
    return config_.margin*t*t*(3.-2.*t);
  }
  bool valid(const moveit::core::RobotState& state) const {
    const double margin=required(state);
    if(!std::isfinite(margin))return false;
    if(margin<=1e-12)return true; // Ordinary collision validation still applies.
    collision_detection::DistanceRequest request;request.group_name=group_;request.enableGroup(scene_->getRobotModel());
    request.type=collision_detection::DistanceRequestType::GLOBAL;request.distance_threshold=margin;
    request.acm=&scene_->getAllowedCollisionMatrix();
    collision_detection::DistanceResult result;
    // Jazzy's GLOBAL FCL callback uses the result's current minimum rather
    // than request.distance_threshold. Seed that bound so far-away meshes
    // are not fully searched just to answer a 10 mm threshold question.
    result.minimum_distance.distance=margin;
    scene_->getCollisionEnvUnpadded()->distanceRobot(request,result,state);
    if(!(result.minimum_distance.distance+1e-9>=margin))return false;
    result.clear();result.minimum_distance.distance=margin;request.acm=&self_acm_;
    scene_->getCollisionEnvUnpadded()->distanceSelf(request,result,state);
    return result.minimum_distance.distance+1e-9>=margin;
  }
private:
  struct Component {std::function<double(const moveit::core::RobotState&)> distance;double scale;};
  planning_scene::PlanningSceneConstPtr scene_;
  moveit::core::RobotState start_;
  Settings config_;std::string group_;bool active_=false;
  collision_detection::AllowedCollisionMatrix self_acm_;
  std::vector<std::string> names_;std::vector<double> scales_;
  std::vector<std::vector<Component>> goals_;
};
inline planning_scene::PlanningScenePtr withPolicy(const planning_scene::PlanningSceneConstPtr& source,
    const planning_interface::MotionPlanRequest& request,Settings config) {
  // Independent snapshots prevent modifying the shared scene or leaking the
  // last request's endpoints. Predicate owns the base, never its own scene.
  auto base=source->diff();base->decoupleParent();
  auto policy=std::make_shared<Policy>(base,request,config);
  auto checked=base->diff();
  checked->setStateFeasibilityPredicate([base,policy](const moveit::core::RobotState& state,bool verbose){
    return base->isStateFeasible(state,verbose)&&policy->valid(state);
  });
  return checked;
}
}
