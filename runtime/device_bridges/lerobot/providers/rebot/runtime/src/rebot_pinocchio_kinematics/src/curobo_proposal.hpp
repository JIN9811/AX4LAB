#pragma once
#include <moveit/planning_interface/planning_interface.hpp>
#include <moveit/robot_state/conversions.hpp>
#include <moveit/robot_trajectory/robot_trajectory.hpp>
#include <moveit/planning_scene/planning_scene.hpp>
#include <atomic>
#include <cmath>

namespace rebot_pinocchio_kinematics {
// This internal planner only supplies a geometric path. It runs inside the
// existing pipeline so all configured request and response adapters still run.
class ProposalContext final : public planning_interface::PlanningContext {
  std::atomic_bool stopped_{false};
public:
  ProposalContext(const planning_scene::PlanningSceneConstPtr& scene,
                  const planning_interface::MotionPlanRequest& request)
    : PlanningContext("RebotCuRobo",request.group_name) {
    setPlanningScene(scene);
    setMotionPlanRequest(request);
  }
  void solve(planning_interface::MotionPlanResponse& res) override {
    using Code=moveit_msgs::msg::MoveItErrorCodes;
    res.error_code.val=Code::INVALID_MOTION_PLAN;
    const auto& req=getMotionPlanRequest();
    const auto& scene=getPlanningScene();
    if((req.group_name!="left_arm" && req.group_name!="right_arm") ||
       req.reference_trajectories.size()!=1 || req.goal_constraints.size()!=1) return;
    const auto& ref=req.reference_trajectories.front();
    if(ref.joint_trajectory.size()!=1 || !ref.cartesian_trajectory.empty())return;
    const auto& path=ref.joint_trajectory.front();
    const auto model=scene->getRobotModel();
    const auto* group=model->getJointModelGroup(req.group_name);
    if(!group || group->getVariableNames()!=path.joint_names ||
       path.points.size()<2 || path.points.size()>4096)return;
    auto state=scene->getCurrentState();
    if(!moveit::core::robotStateMsgToRobotState(scene->getTransforms(),req.start_state,state))return;
    const auto& goals=req.goal_constraints.front().joint_constraints;
    if(goals.size()!=path.joint_names.size())return;
    auto trajectory=std::make_shared<robot_trajectory::RobotTrajectory>(model,req.group_name);
    for(size_t i=0;i<path.points.size();++i) {
      const auto& q=path.points[i].positions;
      if(stopped_ || q.size()!=path.joint_names.size())return;
      for(size_t j=0;j<q.size();++j) {
        if(!std::isfinite(q[j]))return;
        const auto& name=path.joint_names[j];
        if(i==0 && std::abs(q[j]-state.getVariablePosition(name))>1e-6)return;
        if(i+1==path.points.size()){
          const auto it=std::find_if(goals.begin(),goals.end(),[&](const auto& c){return c.joint_name==name;});
          if(it==goals.end() || !std::isfinite(it->position) || std::abs(it->position-q[j])>.0001)return;
        }
      }
      if(i)state.setJointGroupPositions(group,q);
      state.update();
      if(!state.satisfiesBounds(group,1e-6))return;
      trajectory->addSuffixWayPoint(state,0.);
    }
    res.trajectory=trajectory;
    res.error_code.val=Code::SUCCESS;
    res.planner_id="RebotCuRobo";
  }
  void solve(planning_interface::MotionPlanDetailedResponse& res) override {
    res.error_code.val=moveit_msgs::msg::MoveItErrorCodes::PLANNING_FAILED;
  }
  bool terminate() override { stopped_=true;return true; }
  void clear() override { stopped_=false; }
};
}
