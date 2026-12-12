// Recorded 2026-11-03 HOLD vs measured fixture; real MoveIt/FCL and response plugin.
#include <fstream>
#include <iostream>
#include <chrono>
#include <thread>
#include <functional>
#include <limits>
#include <moveit_msgs/msg/collision_object.hpp>
#include <moveit_msgs/srv/get_motion_plan.hpp>
#include <shape_msgs/msg/solid_primitive.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <rclcpp/rclcpp.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/robot_state/conversions.hpp>
#include <moveit/robot_trajectory/robot_trajectory.hpp>
#include <moveit/planning_interface/planning_response_adapter.hpp>
#include <pluginlib/class_loader.hpp>
void check(bool ok,const std::string& message){if(!ok)throw std::runtime_error(message);}
std::string read(const char* path){std::ifstream f(path);check(bool(f),"fixture file missing");return {std::istreambuf_iterator<char>(f),{}};}
int main(int argc,char**argv){
 if(argc!=5)return 2;rclcpp::init(argc,argv);
 try{
  auto node=rclcpp::Node::make_shared("home_recovery_regression");
  node->declare_parameter("planning_physical_execution",true);
  // Exercise the stricter legacy/evidence branch as well as today's 3 mm default.
  node->declare_parameter("planning_home_contact_tolerance_m",.0005);
  robot_model_loader::RobotModelLoader::Options opts(read(argv[1]),read(argv[2]));opts.load_kinematics_solvers=false;
  robot_model_loader::RobotModelLoader loader(node,opts);auto model=loader.getModel();check(bool(model),"model missing");
  auto load=[&](const char* path){moveit::core::RobotState s(model);s.setToDefaultValues();std::ifstream f(path);std::string k;double v;while(f>>k>>v)s.setVariablePosition(k,v);s.update();return s;};
  auto measured=load(argv[3]),held=load(argv[4]);
  auto scene=std::make_shared<planning_scene::PlanningScene>(model);scene->setCurrentState(measured);
  for(auto side:{"left","right"})scene->getAllowedCollisionMatrixNonConst().setEntry(std::string(side)+"_link2",std::string(side)+"_link5",true);
  pluginlib::ClassLoader<planning_interface::PlanningResponseAdapter> plugins("moveit_core","planning_interface::PlanningResponseAdapter");
  auto guard=plugins.createSharedInstance("rebot_pinocchio_kinematics/HomeContactValidation");guard->initialize(node,"");
  auto actual_pub=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",10);
  auto held_pub=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10);
  auto publish=[&](const auto& actual,const auto& command,double age=0.){
   for(int k=0;k<10;++k){
    sensor_msgs::msg::JointState a,h; a.header.stamp=h.header.stamp=node->now()-rclcpp::Duration::from_seconds(age);
    for(auto side:{"left","right"})for(int i=1;i<=6;++i){auto name=std::string(side)+"_joint"+std::to_string(i);a.name.push_back(name);h.name.push_back(name);a.position.push_back(actual.getVariablePosition(name));h.position.push_back(command.getVariablePosition(name));}
    for(auto side:{"left","right"})for(int i=1;i<=2;++i){auto name=std::string(side)+"_gripper_joint"+std::to_string(i);a.name.push_back(name);a.position.push_back(actual.getVariablePosition(name));}
    actual_pub->publish(a);held_pub->publish(h);rclcpp::spin_some(node);std::this_thread::sleep_for(std::chrono::milliseconds(5));
   }
  };
  auto goal=held;goal.setVariablePosition("right_joint2",.05);goal.setVariablePosition("right_joint3",.10);goal.update();
  auto evaluate=[&](const std::vector<moveit::core::RobotState>& points,const std::string& side="right"){
   planning_interface::MotionPlanRequest req;req.group_name=side+"_arm";moveit::core::robotStateToRobotStateMsg(held,req.start_state);
   planning_interface::MotionPlanResponse res;res.error_code=moveit_msgs::msg::MoveItErrorCodes::SUCCESS;
   res.trajectory=std::make_shared<robot_trajectory::RobotTrajectory>(model,side+"_arm");
   for(const auto& p:points)res.trajectory->addSuffixWayPoint(p,.5);
   guard->adapt(scene,req,res);
   if(res.trajectory)for(int i=1;i<=6;++i){auto name=side+"_joint"+std::to_string(i);check(res.trajectory->getFirstWayPoint().getVariablePosition(name)==points.front().getVariablePosition(name),"validator mutated command");}
   return res.error_code.val==moveit_msgs::msg::MoveItErrorCodes::SUCCESS && bool(res.trajectory);
  };
  publish(measured,held);check(evaluate({held,goal}),"recorded clear measured pose with small HOLD error must allow separating path");std::cout<<"PASS recorded escape\n";
  auto left_goal=held;left_goal.setVariablePosition("left_joint2",.05);left_goal.setVariablePosition("left_joint3",.1);left_goal.update();
  publish(measured,held);check(evaluate({held,left_goal},"left"),"left recorded escape rejected");
  auto original=guard;
  guard=plugins.createSharedInstance("rebot_pinocchio_kinematics/HomeContactValidation");guard->initialize(node,"");
  check(!evaluate({held,goal}),"missing feedback accepted");guard=original;
  node->set_parameter(rclcpp::Parameter("planning_physical_execution",false));
  guard=plugins.createSharedInstance("rebot_pinocchio_kinematics/HomeContactValidation");guard->initialize(node,"");
  check(!evaluate({held,goal}),"nonphysical mode relaxed legacy cap");guard=original;
  node->set_parameter(rclcpp::Parameter("planning_physical_execution",true));
  publish(measured,held);check(!evaluate({held}),"deep moving-arm overlap must be resolved, not held forever");
  auto deeper=held;deeper.setVariablePosition("right_joint3",held.getVariablePosition("right_joint3")-.005);deeper.update();
  publish(measured,held);check(!evaluate({held,deeper,goal}),"deepening path accepted");
  publish(measured,held);check(!evaluate({held,goal,held,goal}),"contact re-entry accepted");
  publish(measured,held,.2);check(!evaluate({held,goal}),"stale measurements accepted");
  publish(held,held);check(!evaluate({held,goal}),"real measured overlap above old cap accepted");
  auto far=measured;far.setVariablePosition("right_joint1",held.getVariablePosition("right_joint1")+.03);far.update();
  publish(far,held);check(!evaluate({held,goal}),"more than one degree mismatch accepted");
  auto changed=held;changed.setVariablePosition("right_joint1",held.getVariablePosition("right_joint1")+.001);changed.update();
  publish(measured,changed);check(!evaluate({held,goal}),"start differs from current retained command");
  publish(measured,held);check(!evaluate({goal}),"first waypoint jumped from HOLD");
  publish(measured,held,-.2);check(!evaluate({held,goal}),"future dated measurements accepted");
  publish(measured,held);std::this_thread::sleep_for(std::chrono::milliseconds(120));check(!evaluate({held,goal}),"expired cached measurement accepted");
  sensor_msgs::msg::JointState incomplete;incomplete.header.stamp=node->now();incomplete.name={"right_joint1"};incomplete.position={0.};
  actual_pub->publish(incomplete);std::this_thread::sleep_for(std::chrono::milliseconds(10));rclcpp::spin_some(node);
  check(!evaluate({held,goal}),"partial measurement accepted");
  moveit_msgs::msg::CollisionObject obstacle;obstacle.id="test_new_obstacle";obstacle.header.frame_id=model->getModelFrame();obstacle.operation=obstacle.ADD;
  shape_msgs::msg::SolidPrimitive box;box.type=box.BOX;box.dimensions={.02,.02,.02};obstacle.primitives.push_back(box);
  geometry_msgs::msg::Pose pose;const auto xyz=goal.getGlobalLinkTransform("right_tcp").translation();pose.position.x=xyz.x();pose.position.y=xyz.y();pose.position.z=xyz.z();pose.orientation.w=1.;obstacle.primitive_poses.push_back(pose);scene->processCollisionObjectMsg(obstacle);
  publish(measured,held);check(!evaluate({held,goal}),"new environmental collision accepted");
  obstacle.operation=obstacle.REMOVE;scene->processCollisionObjectMsg(obstacle);
  auto publisher_node=rclcpp::Node::make_shared("feedback_during_planning");
  auto a_pub=publisher_node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",10);
  auto h_pub=publisher_node->create_publisher<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10);
  auto timer=publisher_node->create_wall_timer(std::chrono::milliseconds(10),[&](){
    sensor_msgs::msg::JointState a,h;moveit_msgs::msg::RobotState ar,hr;
    moveit::core::robotStateToRobotStateMsg(measured,ar);moveit::core::robotStateToRobotStateMsg(held,hr);
    a=ar.joint_state;h=hr.joint_state;a.header.stamp=h.header.stamp=publisher_node->now();a_pub->publish(a);h_pub->publish(h);
  });
  auto service=node->create_service<moveit_msgs::srv::GetMotionPlan>("/test_blocking_plan",[&](const std::shared_ptr<moveit_msgs::srv::GetMotionPlan::Request>,std::shared_ptr<moveit_msgs::srv::GetMotionPlan::Response> response){
    std::this_thread::sleep_for(std::chrono::milliseconds(250));
    response->motion_plan_response.error_code.val=evaluate({held,goal})?1:99999;
  });
  auto client=publisher_node->create_client<moveit_msgs::srv::GetMotionPlan>("/test_blocking_plan");
  rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(),4);executor.add_node(node);executor.add_node(publisher_node);
  std::thread spinning([&](){executor.spin();});
  bool long_plan_ok=false;
  if(client->wait_for_service(std::chrono::seconds(2))){
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    auto response=client->async_send_request(std::make_shared<moveit_msgs::srv::GetMotionPlan::Request>());
    if(response.wait_for(std::chrono::seconds(2))==std::future_status::ready)long_plan_ok=response.get()->motion_plan_response.error_code.val==1;
  }
  executor.cancel();spinning.join();executor.remove_node(node);executor.remove_node(publisher_node);
  check(long_plan_ok,"feedback must stay fresh while a 250ms planning service occupies the default group");
  publish(measured,held);auto saved_held=held;held.setVariablePosition("left_gripper_joint1",std::numeric_limits<double>::quiet_NaN());
  check(!evaluate({held,goal}),"nonfinite inactive finger accepted");held=saved_held;
  auto isolated_node=rclcpp::Node::make_shared("home_gap_default_regression");
  guard=plugins.createSharedInstance("rebot_pinocchio_kinematics/HomeContactValidation");guard->initialize(isolated_node,"");
  check(evaluate({held,goal}),"3mm default rejected existing home overlap in isolated planning");
  check(evaluate({held,left_goal},"left"),"3mm default rejected left home overlap");
  check(!evaluate({held,deeper,goal}),"3mm gap allowed deepening contact");
  obstacle.operation=obstacle.ADD;scene->processCollisionObjectMsg(obstacle);
  check(!evaluate({held,goal}),"3mm gap allowed new environmental collision");
  std::cout<<"PASS: both-arm escape, unchanged command, feedback, contact progression, obstacle, blocking-service and 3mm isolated-gap cases\n";rclcpp::shutdown();return 0;
 }catch(const std::exception&e){std::cerr<<"FAIL "<<e.what()<<"\n";rclcpp::shutdown();return 1;}
}
