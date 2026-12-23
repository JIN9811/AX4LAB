// Offline regression: a recovered session must not sample a negative home goal.
#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <thread>
#include <sensor_msgs/msg/joint_state.hpp>
#include <rclcpp/rclcpp.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/planning_interface/planning_request_adapter.hpp>
#include <pluginlib/class_loader.hpp>
std::string read(const char* path) {
  std::ifstream f(path); return {std::istreambuf_iterator<char>(f), {}};
}
void check(bool ok, const char* why) {if (!ok) throw std::runtime_error(why);}
int main(int argc, char** argv) {
  if (argc != 3) return 2;
  rclcpp::init(argc, argv);
  try {
    auto n = rclcpp::Node::make_shared("check_recovery_goal_constraints");
    n->declare_parameter("planning_recovery_joint_names", std::vector<std::string>{"right_joint2"});
    n->declare_parameter("planning_recovery_lower", std::vector<double>{0.});
    n->declare_parameter("planning_recovery_upper", std::vector<double>{3.14});
    robot_model_loader::RobotModelLoader::Options opts(read(argv[1]), read(argv[2]));
    opts.load_kinematics_solvers = false;
    robot_model_loader::RobotModelLoader loader(n, opts);
    auto scene = std::make_shared<planning_scene::PlanningScene>(loader.getModel());
    pluginlib::ClassLoader<planning_interface::PlanningRequestAdapter> plugins("moveit_core", "planning_interface::PlanningRequestAdapter");
    auto adapter = plugins.createSharedInstance("rebot_pinocchio_kinematics/MeasuredStartBounds");
    adapter->initialize(n, "");
    for (double goal : {0., 3.14, 1.}) {
      planning_interface::MotionPlanRequest req;
      req.group_name = "right_arm";
      req.start_state.is_diff = true;
      for(int i=1;i<=6;++i) {
        req.start_state.joint_state.name.push_back("right_joint"+std::to_string(i));
        req.start_state.joint_state.position.push_back(0.);
      }
      moveit_msgs::msg::Constraints c;
      moveit_msgs::msg::JointConstraint j;
      j.joint_name = "right_joint2"; j.position = goal;
      j.tolerance_above = j.tolerance_below = .0001; j.weight = 1.;
      c.joint_constraints.push_back(j); req.goal_constraints.push_back(c);
      auto code = adapter->adapt(scene, req);
      check(code.val == 1, "valid goal rejected");
      const auto& out = req.goal_constraints[0].joint_constraints[0];
      check(out.position == goal, "home position changed");
      check(out.position-out.tolerance_below >= 0., "home sampling still extends below official lower bound");
      check(out.position+out.tolerance_above <= 3.14, "home sampling still extends above official upper bound");
      if (goal == 1.) check(out.tolerance_below == .0001 && out.tolerance_above == .0001, "interior tolerance changed");
    }
    // RViz keeps an idle arm at measured q, but physical planning starts at
    // the retained MIT target. Do not ask an overrun joint to move outward
    // merely to reproduce that measured tracking error.
    auto physical = rclcpp::Node::make_shared("check_measured_idle_recovery_goal");
    physical->declare_parameter("planning_hold_start", true);
    physical->declare_parameter("planning_physical_execution", true);
    physical->declare_parameter("planning_recovery_joint_names", std::vector<std::string>{"right_joint2"});
    physical->declare_parameter("planning_recovery_lower", std::vector<double>{0.});
    physical->declare_parameter("planning_recovery_upper", std::vector<double>{3.14});
    auto guarded = plugins.createSharedInstance("rebot_pinocchio_kinematics/MeasuredStartBounds");
    guarded->initialize(physical, "");
    for (const std::string side : {"left", "right"}) {
      const std::vector<std::string> fingers{side+"_gripper_joint1", side+"_gripper_joint2"};
      for (double overrun : {1e-6, -1e-6, 1e-3, -1e-3}) {
        const double rail = overrun > 0. ? .05 : 0.;
        planning_interface::MotionPlanRequest req;
        req.group_name = side+"_gripper";
        req.start_state.is_diff = true;
        req.start_state.joint_state.name = fingers;
        req.start_state.joint_state.position = {rail+overrun, rail+overrun};
        const auto code = guarded->adapt(scene, req);
        if (std::abs(overrun) > 1e-4) {
          check(code.val == moveit_msgs::msg::MoveItErrorCodes::START_STATE_INVALID,
                "gripper start with large overrun must fail");
          continue;
        }
        check(code.val == 1, "gripper encoder noise rejected at rail");
        const auto& start = req.start_state.joint_state;
        for (const auto& finger : fingers) {
          const auto it = std::find(start.name.begin(), start.name.end(), finger);
          check(it != start.name.end() && start.position[it-start.name.begin()] == rail,
                "gripper start was not projected to rail");
        }
      }
    }
    auto pub=physical->create_publisher<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10);
    const double retained=-.03268231451511383, measured=-.0330657958984375;
    for(double target : {measured,retained,-.02,0.,.5,-.04}) {
      planning_interface::MotionPlanRequest req;req.group_name="right_arm";req.start_state.is_diff=true;
      sensor_msgs::msg::JointState h;
      for(int i=1;i<=6;++i) {
        auto name="right_joint"+std::to_string(i);h.name.push_back(name);h.position.push_back(i==2?retained:0.);
        req.start_state.joint_state.name.push_back(name);req.start_state.joint_state.position.push_back(i==2?measured:0.);
      }
      for(int i=0;i<20;++i) {h.header.stamp=physical->now();pub->publish(h);rclcpp::spin_some(physical);std::this_thread::sleep_for(std::chrono::milliseconds(5));}
      moveit_msgs::msg::Constraints c;moveit_msgs::msg::JointConstraint j;
      j.joint_name="right_joint2";j.position=target;j.tolerance_above=j.tolerance_below=.0001;j.weight=1.;
      c.joint_constraints.push_back(j);req.goal_constraints.push_back(c);
      check(guarded->adapt(scene,req).val==1,"held-start request rejected");
      const auto& out=req.goal_constraints[0].joint_constraints[0];
      if(target==measured) check(out.position==retained,"idle measured overrun must keep retained target");
      else check(out.position==target,"explicit inward/deeper/interior goal changed");
      if(target==measured || target==retained)check(out.tolerance_below==0.,"idle goal sampling must not move farther outside");
      if(target==0.)check(out.tolerance_below==0.,"home goal sampling must stay in official bounds");
      if(target==.5)check(out.tolerance_below==.0001 && out.tolerance_above==.0001,"interior tolerance changed");
      for(size_t i=0;i<req.start_state.joint_state.name.size();++i)
        if(req.start_state.joint_state.name[i]=="right_joint2")check(req.start_state.joint_state.position[i]==retained,"retained MIT start changed");
    }
    std::cout << "PASS recovery goal bounds: lower, upper, interior; original goal retained\n";
  } catch (const std::exception& e) {std::cerr << e.what() << '\n'; return 1;}
  rclcpp::shutdown();
}
