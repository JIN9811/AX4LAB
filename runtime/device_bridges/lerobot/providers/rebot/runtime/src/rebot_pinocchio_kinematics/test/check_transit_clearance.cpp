#include "../src/transit_clearance.hpp"
#include <urdf_parser/urdf_parser.h>
#include <srdfdom/model.h>
#include <moveit/robot_state/conversions.hpp>
#include <iostream>
using namespace transit_clearance;
int main(int argc,char** argv) {
  rclcpp::init(argc,argv);
  const std::string xml=R"(<robot name="clearance_test"><link name="world"/>
<link name="left_slide"/><joint name="left_joint1" type="prismatic"><parent link="world"/><child link="left_slide"/><axis xyz="1 0 0"/><limit lower="-2" upper="2" effort="10" velocity="1"/></joint>
<link name="left_link2"><collision><geometry><sphere radius="0.01"/></geometry></collision></link><joint name="left_joint2" type="prismatic"><parent link="left_slide"/><child link="left_link2"/><axis xyz="0 1 0"/><limit lower="-2" upper="2" effort="10" velocity="1"/></joint>
<link name="left_tool"/><joint name="left_roll" type="revolute"><parent link="left_link2"/><child link="left_tool"/><axis xyz="1 0 0"/><limit lower="-3.14" upper="3.14" effort="10" velocity="1"/></joint>
<link name="right_link1"><collision><geometry><sphere radius="0.01"/></geometry></collision></link><joint name="right_fixed" type="fixed"><parent link="world"/><child link="right_link1"/><origin xyz="0.5 0 0"/></joint>
<link name="table_top"><collision><geometry><sphere radius="0.01"/></geometry></collision></link><joint name="table_fixed" type="fixed"><parent link="world"/><child link="table_top"/><origin xyz="0 -0.5 0"/></joint></robot>)";
  auto urdf=urdf::parseURDF(xml);auto srdf=std::make_shared<srdf::Model>();
  srdf->initString(*urdf,R"(<robot name="clearance_test"><group name="left_arm"><joint name="left_joint1"/><joint name="left_joint2"/><joint name="left_roll"/></group><group name="both_arms"><group name="left_arm"/></group></robot>)");
  auto model=std::make_shared<moveit::core::RobotModel>(urdf,srdf);
  auto scene=std::make_shared<planning_scene::PlanningScene>(model);
  auto pose=[&](double x,double y=0.){auto s=scene->getCurrentState();s.setVariablePosition("left_joint1",x);s.setVariablePosition("left_joint2",y);s.update();return s;};
  planning_interface::MotionPlanRequest request;request.group_name="left_arm";
  moveit::core::robotStateToRobotStateMsg(pose(-1.),request.start_state);
  moveit_msgs::msg::Constraints goal;
  for(auto pair:std::vector<std::pair<std::string,double>>{{"left_joint1",1.},{"left_joint2",0.}}){moveit_msgs::msg::JointConstraint c;c.joint_name=pair.first;c.position=pair.second;c.weight=1.;goal.joint_constraints.push_back(c);}
  request.goal_constraints.push_back(goal);
  Policy policy(scene,request,Settings{.01,.15,.05});
  int failed=0;auto check=[&](bool ok,const char* label){std::cout<<(ok?"PASS ":"FAIL ")<<label<<std::endl;failed+=!ok;};
  check(policy.required(pose(-1.))==0. && policy.required(pose(1.))==0.,"preserve exact start and goal");
  check(std::abs(policy.required(pose(-.975))-.005)<1e-9,"smooth half margin near prismatic start");
  check(std::abs(policy.required(pose(.975))-.005)<1e-9,"smooth half margin near prismatic goal");
  check(std::abs(policy.required(pose(0.))-.01)<1e-9,"full 10 mm in transit");
  check(!policy.valid(pose(.475)),"other arm 5 mm gap rejected");
  check(policy.valid(pose(.46)),"other arm 20 mm gap accepted");
  check(!policy.valid(pose(0.,-.475)),"table 5 mm gap rejected");
  moveit_msgs::msg::CollisionObject obstacle;obstacle.id="fixture";obstacle.header.frame_id="world";obstacle.operation=obstacle.ADD;
  shape_msgs::msg::SolidPrimitive sphere;sphere.type=sphere.SPHERE;sphere.dimensions={.01};obstacle.primitives.push_back(sphere);
  geometry_msgs::msg::Pose p;p.orientation.w=1.;p.position.y=.025;obstacle.primitive_poses.push_back(p);scene->processCollisionObjectMsg(obstacle);
  Policy world(scene,request,Settings{.01,.15,.05});
  check(!world.valid(pose(0.)),"world object 5 mm gap rejected");
  auto checked=withPolicy(scene,request,Settings{.01,.15,.05});
  check(!checked->isStateFeasible(pose(0.)),"planner scene predicate enforces margin");
  check(scene->isStateFeasible(pose(0.)),"original scene unchanged");
  check(checked->isStateColliding(pose(0.,.025),"left_arm"),"ordinary collision test remains active");
  auto disabled=withPolicy(scene,request,Settings{0.,.15,.05});
  check(disabled->isStateFeasible(pose(0.)) && disabled->isStateColliding(pose(0.,.025),"left_arm"),"zero option restores margin only");
  scene->setStateFeasibilityPredicate([](const auto& s,bool){return s.getVariablePosition("left_joint1")<.8;});
  auto chained=withPolicy(scene,request,Settings{.01,.15,.05});
  check(!chained->isStateFeasible(pose(1.)),"pre-existing feasibility rule retained");
  scene->setStateFeasibilityPredicate({});
  auto next=request;next.goal_constraints.front().joint_constraints.front().position=.7;
  Policy independent(scene,next,Settings{.01,.15,.05});
  check(independent.required(pose(.7))==0. && policy.required(pose(.7))>.0099,"request endpoints do not leak");
  moveit_msgs::msg::AttachedCollisionObject attachment;attachment.link_name="left_link2";attachment.object=obstacle;attachment.object.id="soft_finger";attachment.object.header.frame_id="left_link2";attachment.object.primitive_poses[0].position.y=.1;attachment.touch_links={"left_link2"};scene->processAttachedCollisionObjectMsg(attachment);
  obstacle.id="tool_fixture";obstacle.primitive_poses[0].position.x=-.5;obstacle.primitive_poses[0].position.y=.125;scene->processCollisionObjectMsg(obstacle);
  moveit::core::robotStateToRobotStateMsg(pose(-1.),request.start_state);
  Policy tooling(scene,request,Settings{.01,.15,.05});check(!tooling.valid(pose(-.5)),"attached tool 5 mm world gap rejected");
  auto tolerant=request;
  tolerant.goal_constraints[0].joint_constraints[0].tolerance_below=.2;
  Policy joint_region(scene,tolerant,Settings{.01,.15,.05});
  check(joint_region.required(pose(.800001))==0. && joint_region.required(pose(.799999))<1e-9,"joint tolerance boundary is continuous");
  auto position=request;position.goal_constraints.clear();
  moveit_msgs::msg::Constraints pc_goal;moveit_msgs::msg::PositionConstraint pc;
  pc.header.frame_id="world";pc.link_name="left_tool";pc.weight=1.;
  sphere.dimensions={.05};p.position.x=1.;p.position.y=0.;
  pc.constraint_region.primitives={sphere};pc.constraint_region.primitive_poses={p};pc_goal.position_constraints={pc};position.goal_constraints={pc_goal};
  Policy position_region(scene,position,Settings{.01,.15,.05});
  check(position_region.required(pose(.950001))<1e-9 && position_region.required(pose(.949999))<1e-9,"position tolerance boundary is continuous");
  p.position.x=.5;position.goal_constraints[0].position_constraints[0].constraint_region.primitives.push_back(sphere);
  position.goal_constraints[0].position_constraints[0].constraint_region.primitive_poses.push_back(p);
  Policy multi_region(scene,position,Settings{.01,.15,.05});
  check(multi_region.required(pose(.949999))<1e-9,"multiple position regions use nearest region");
  auto rotation=request;rotation.goal_constraints.clear();moveit_msgs::msg::Constraints oc_goal;moveit_msgs::msg::OrientationConstraint oc;
  oc.header.frame_id="world";oc.link_name="left_tool";oc.orientation.w=1.;oc.weight=1.;
  oc.absolute_x_axis_tolerance=.05;oc.absolute_y_axis_tolerance=.05;oc.absolute_z_axis_tolerance=.05;
  oc_goal.orientation_constraints={oc};rotation.goal_constraints={oc_goal};
  auto rolled=[&](double angle){auto s=pose(0.);s.setVariablePosition("left_roll",angle);s.update();return s;};
  Policy rotation_region(scene,rotation,Settings{.01,.15,.05});
  check(rotation_region.required(rolled(.049999))<1e-9 && rotation_region.required(rolled(.050001))<1e-9,"orientation tolerance boundary is continuous");
  rotation.goal_constraints[0].orientation_constraints[0].absolute_z_axis_tolerance=6.283185307;
  Policy free_yaw(scene,rotation,Settings{.01,.15,.05});
  check(free_yaw.required(rolled(.25))>.0099,"free yaw does not erase roll clearance");
  auto malformed=request;malformed.goal_constraints.push_back(request.goal_constraints.front());
  malformed.goal_constraints.back().joint_constraints[0].position=std::numeric_limits<double>::quiet_NaN();
  bool malformed_rejected=false;try{Policy bad(scene,malformed,Settings{.01,.15,.05});}catch(const std::exception&){malformed_rejected=true;}
  check(malformed_rejected,"malformed alternative goal cannot disable clearance");
  bool invalid=false;try{Policy bad(scene,request,Settings{-.01,.15,.05});}catch(const std::exception&){invalid=true;}check(invalid,"invalid settings rejected");
  rclcpp::shutdown();return failed?1:0;
}
