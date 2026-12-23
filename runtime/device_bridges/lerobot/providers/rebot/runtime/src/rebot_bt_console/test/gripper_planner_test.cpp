#include "rebot_bt_console/gripper_planner.hpp"
#include <moveit/task_constructor/task.h>
#include <moveit/task_constructor/stages/fixed_state.h>
#include <moveit/task_constructor/stages/move_to.h>
#include <moveit/planning_scene/planning_scene.hpp>
#include <urdf_parser/urdf_parser.h>
#include <srdfdom/model.h>
#include <cmath>
#include <iostream>
namespace mtc=moveit::task_constructor;
int main(int argc,char**argv) {
  rclcpp::init(argc,argv);
  auto urdf=urdf::parseURDF(R"(<robot name="gripper_regression"><link name="base"/><link name="finger"/>
    <joint name="finger_joint" type="prismatic"><parent link="base"/><child link="finger"/>
    <axis xyz="1 0 0"/><limit lower="-0.01" upper="0.06" effort="10" velocity="0.05"/></joint></robot>)");
  auto srdf=std::make_shared<srdf::Model>();
  srdf->initString(*urdf,R"(<robot name="gripper_regression"><group name="gripper"><joint name="finger_joint"/></group></robot>)");
  auto model=std::make_shared<moveit::core::RobotModel>(urdf,srdf);
  auto bounds=model->getVariableBounds("finger_joint");bounds.acceleration_bounded_=true;bounds.max_acceleration_=.1;bounds.min_acceleration_=-.1;
  model->getJointModel("finger_joint")->setVariableBounds("finger_joint",bounds);
  for (const auto& [measured, expected] : std::vector<std::pair<double,double>>{
      {-.0101, -.01}, {.0601, .06}, {-.010101, -.010101}, {.060101, .060101}, {.025, .025}}) {
    moveit::core::RobotState feedback(model);feedback.setToDefaultValues();
    feedback.setVariablePosition("finger_joint", measured);
    auto planning = feedback;
    rebot_bt::normalize_measured_gripper_start(planning);
    if (std::abs(planning.getVariablePosition("finger_joint")-expected)>1e-12 ||
        feedback.getVariablePosition("finger_joint")!=measured) return 4;
  }
  const double goal=.0471238898038469;
  // Both measured starts are within 1 mm of open. Default MTC timing used to
  // discard this motion and return the measured start as the final command.
  for(double measured:{.047064450383186344,.04751429319381714}) {
    mtc::Task task;task.setRobotModel(model);
    auto scene=std::make_shared<planning_scene::PlanningScene>(model);
    scene->getCurrentStateNonConst().setVariablePosition("finger_joint",measured);scene->getCurrentStateNonConst().update();
    auto start=std::make_unique<mtc::stages::FixedState>("measured");start->setState(scene);task.add(std::move(start));
    auto move=std::make_unique<mtc::stages::MoveTo>("open",rebot_bt::gripper_planner());move->setGroup("gripper");move->setGoal(std::map<std::string,double>{{"finger_joint",goal}});task.add(std::move(move));
    if(!task.plan(1)||task.solutions().empty())return 1;
    moveit_task_constructor_msgs::msg::Solution result;task.solutions().front()->toMsg(result);
    bool checked=false;
    for(const auto& sub:result.sub_trajectory) {
      const auto& p=sub.trajectory.joint_trajectory.points;if(p.empty())continue;
      if(p.size()<2||std::abs(p.front().positions.at(0)-measured)>1e-10||std::abs(p.back().positions.at(0)-goal)>1e-10) {
        std::cerr<<"Gripper target lost: start="<<measured<<" end="<<p.back().positions.at(0)<<" points="<<p.size()<<std::endl;return 2;
      }
      checked=true;
    }
    if(!checked)return 3;
  }
  rclcpp::shutdown();return 0;
}
