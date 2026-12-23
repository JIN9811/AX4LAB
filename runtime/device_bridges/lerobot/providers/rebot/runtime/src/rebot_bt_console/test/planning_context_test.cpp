#include "rebot_bt_console/planning_context.hpp"
#include "rebot_bt_console/trajectory.hpp"
#include <sensor_msgs/msg/joint_state.hpp>
#include <chrono>
#include <future>
#include <iostream>

int main(int argc,char** argv) {
  rclcpp::init(argc,argv);
  auto owner=std::make_shared<rclcpp::Node>("planning_context_fixture");
  const std::string urdf=R"(<robot name="fixture"><link name="base"/><link name="left_gripper_end"/><link name="finger"/>
    <joint name="joint" type="revolute"><parent link="base"/><child link="left_gripper_end"/>
    <axis xyz="0 0 1"/><limit lower="-1" upper="1" velocity="1" effort="10"/></joint>
    <joint name="left_gripper_joint1" type="prismatic"><parent link="left_gripper_end"/><child link="finger"/>
    <axis xyz="1 0 0"/><limit lower="0" upper="0.03" velocity="1" effort="10"/></joint></robot>)";
  const std::string srdf=R"(<robot name="fixture"><group name="left_arm"><joint name="joint"/></group>
    <group name="left_gripper"><joint name="left_gripper_joint1"/></group></robot>)";
  auto publisher=owner->create_publisher<sensor_msgs::msg::JointState>("/context_test/feedback",10);
  int result=0;
  for(int generation=0;generation<3;++generation) {
    auto planning=rebot_bt::make_planning_context(owner,{
      rclcpp::Parameter("robot_description",urdf),rclcpp::Parameter("robot_description_semantic",srdf),
      rclcpp::Parameter("ompl.planning_plugins",std::vector<std::string>{"ompl_interface/OMPLPlanner"})});
    if(!planning->model->getEndEffector("left_gripper") ||
       planning->fingerprint!=rebot_bt::model_fingerprint(urdf,srdf) ||
       planning->parameters.at(1).as_string()!=srdf) {
      std::cerr<<"Missing eef metadata or changed source model identity\n";result=1;break;
    }
    // Physical planning adapters subscribe on this node. Its callbacks must
    // run independently while the task worker is occupied planning a motion.
    auto received=std::make_shared<std::promise<double>>();auto done=received->get_future();
    auto once=std::make_shared<std::atomic_bool>(false);
    auto subscription=planning->node->create_subscription<sensor_msgs::msg::JointState>(
      "/context_test/feedback",10,[received,once](sensor_msgs::msg::JointState::ConstSharedPtr msg){
        if(!once->exchange(true))received->set_value(msg->position.at(0));
      });
    const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(2);
    while(done.wait_for(std::chrono::milliseconds(10))!=std::future_status::ready &&
          std::chrono::steady_clock::now()<deadline) {
      sensor_msgs::msg::JointState msg;msg.name={"joint"};msg.position={double(generation)};publisher->publish(msg);
    }
    if(done.wait_for(std::chrono::milliseconds(0))!=std::future_status::ready || done.get()!=generation) {
      std::cerr<<"Refreshed planner node did not receive joint feedback\n";result=1;break;
    }
    subscription.reset();planning.reset();  // Joins the old executor before replacing its model.
  }
  owner.reset();rclcpp::shutdown();return result;
}
