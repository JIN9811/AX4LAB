// Real MoveIt/FCL regression for the 2026-11-13 partial-arm request.
// Never run on a physical ROS domain. No action clients or motor interfaces.
#include <cstdlib>
#include <fstream>
#include <filesystem>
#include <iostream>
#include <thread>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include "../src/home_contact_validation.cpp"

std::string read(const char* path) {
  std::ifstream f(path); if(!f) throw std::runtime_error("missing fixture");
  return {std::istreambuf_iterator<char>(f), {}};
}
int main(int argc,char** argv) {
  if(argc!=5 || !std::getenv("ROS_DOMAIN_ID") || std::string(std::getenv("ROS_DOMAIN_ID"))!="188") return 2;
  rclcpp::init(argc,argv);
  try {
    auto node=rclcpp::Node::make_shared("scoped_home_regression");
    node->declare_parameter("planning_physical_execution",true);
    robot_model_loader::RobotModelLoader::Options options(read(argv[1]),read(argv[2]));
    options.load_kinematics_solvers=false;
    robot_model_loader::RobotModelLoader loader(node,options);auto model=loader.getModel();
    auto load=[&](const char* path) {
      moveit::core::RobotState state(model);state.setToDefaultValues();
      std::ifstream f(path);std::string key;double value;
      while(f>>key>>value)state.setVariablePosition(key,value);
      state.update();return state;
    };
    const auto recorded_actual=load(argv[3]),recorded_held=load(argv[4]);
    auto actual=recorded_actual,held=recorded_held;
    auto scene=std::make_shared<planning_scene::PlanningScene>(model);
    rebot_pinocchio_kinematics::HomeContactValidation guard;guard.initialize(node,"");
    auto ap=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",10);
    auto hp=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10);
    auto publish=[&](double age=0.) {
      for(int k=0;k<40;++k) {
        moveit_msgs::msg::RobotState a,h;
        moveit::core::robotStateToRobotStateMsg(actual,a);moveit::core::robotStateToRobotStateMsg(held,h);
        a.joint_state.header.stamp=h.joint_state.header.stamp=node->now()-rclcpp::Duration::from_seconds(age);
        ap->publish(a.joint_state);hp->publish(h.joint_state);rclcpp::spin_some(node);
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
      }
    };
    auto evaluate=[&](const std::string& group,const std::vector<moveit::core::RobotState>& points) {
      scene->setCurrentState(actual);
      planning_interface::MotionPlanRequest request;request.group_name=group;
      moveit::core::robotStateToRobotStateMsg(points.front(),request.start_state);
      planning_interface::MotionPlanResponse response;response.error_code=moveit_msgs::msg::MoveItErrorCodes::SUCCESS;
      response.trajectory=std::make_shared<robot_trajectory::RobotTrajectory>(model,group);
      for(const auto& point:points)response.trajectory->addSuffixWayPoint(point,.5);
      guard.adapt(scene,request,response);
      if(response.trajectory)for(const auto& name:model->getJointModelGroup(group)->getVariableNames())
        if(response.trajectory->getFirstWayPoint().getVariablePosition(name)!=points.front().getVariablePosition(name))
          throw std::runtime_error("command was mutated");
      return response.error_code.val==1 && bool(response.trajectory);
    };
    int failures=0;
    auto check=[&](bool good,const std::string& label) {std::cout<<(good?"PASS ":"FAIL ")<<label<<std::endl;failures+=!good;};
    for(const auto& side:{std::string("right"),std::string("left")}) {
      actual=recorded_actual;held=recorded_held;
      if(side=="left")for(int i=1;i<=6;++i) {
        actual.setVariablePosition("left_joint"+std::to_string(i),recorded_actual.getVariablePosition("right_joint"+std::to_string(i)));
        held.setVariablePosition("left_joint"+std::to_string(i),recorded_held.getVariablePosition("right_joint"+std::to_string(i)));
        actual.setVariablePosition("right_joint"+std::to_string(i),recorded_actual.getVariablePosition("left_joint"+std::to_string(i)));
        held.setVariablePosition("right_joint"+std::to_string(i),recorded_held.getVariablePosition("left_joint"+std::to_string(i)));
      }
      actual.update();held.update();auto start=actual;
      for(int i=1;i<=6;++i)start.setVariablePosition(side+"_joint"+std::to_string(i),held.getVariablePosition(side+"_joint"+std::to_string(i)));
      start.update();auto goal=start;
      // Small separation along the observed wrist direction, no altered other-arm command.
      goal.setVariablePosition(side+"_joint4",actual.getVariablePosition(side+"_joint4"));goal.update();
      publish();check(evaluate(side+"_arm",{start,goal}),side+" separating recovery with inactive arm measured and S3 > 0.05 rad");
      std::ifstream recorded_path(std::filesystem::path(argv[3]).parent_path()/"right_home_path.txt");
      std::vector<moveit::core::RobotState> home_path;
      double q1;
      while(recorded_path>>q1) {
        auto waypoint=start;waypoint.setVariablePosition(side+"_joint1",q1);
        for(int i=2;i<=6;++i) {double q;if(!(recorded_path>>q))throw std::runtime_error("incomplete recorded trajectory");waypoint.setVariablePosition(side+"_joint"+std::to_string(i),q);}
        waypoint.update();home_path.push_back(waypoint);
      }
      if(home_path.empty())throw std::runtime_error("missing recorded home path");
      publish();check(!evaluate(side+"_arm",home_path),side+" rejects direct home path that deepens its contact");
      publish(.2);check(!evaluate(side+"_arm",{start,goal}),side+" rejects stale feedback");
      auto bad=start;const auto other=side=="left"?"right":"left";
      bad.setVariablePosition(std::string(other)+"_joint1",bad.getVariablePosition(std::string(other)+"_joint1")+.03);bad.update();
      publish();check(!evaluate(side+"_arm",{bad,goal}),side+" rejects displaced inactive arm");
      const auto saved_held=held;
      held.setVariablePosition(std::string(other)+"_joint1",actual.getVariablePosition(std::string(other)+"_joint1")+.03);held.update();
      publish();check(!evaluate(side+"_arm",{start,goal}),side+" rejects inactive HOLD more than one degree from actual");held=saved_held;
      const auto saved=actual;actual=start;publish();check(!evaluate(side+"_arm",{start,goal}),side+" rejects measured collision");actual=saved;
      publish();check(!evaluate(side+"_arm",{start,goal,start}),side+" rejects re-entry into contact");
      auto deeper=start;deeper.setVariablePosition(side+"_joint4",start.getVariablePosition(side+"_joint4")-.02);deeper.update();
      publish();check(!evaluate(side+"_arm",{start,deeper,goal}),side+" rejects worsening overlap");
    }
    rclcpp::shutdown();return failures?1:0;
  } catch(const std::exception& e) {std::cerr<<e.what()<<std::endl;rclcpp::shutdown();return 1;}
}
