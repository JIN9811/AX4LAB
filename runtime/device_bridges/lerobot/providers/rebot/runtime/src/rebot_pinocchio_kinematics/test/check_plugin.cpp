#include <fstream>
#include <iostream>
#include <chrono>
#include <limits>
#include <thread>
#include <sensor_msgs/msg/joint_state.hpp>
#include <rclcpp/rclcpp.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/robot_state/robot_state.hpp>
#include <moveit/kinematics_base/kinematics_base.hpp>
#include <pluginlib/class_loader.hpp>
#include <tf2_eigen/tf2_eigen.hpp>
#include <moveit/planning_interface/planning_request_adapter.hpp>
#include <moveit/planning_interface/planning_response_adapter.hpp>
#include <moveit/robot_trajectory/robot_trajectory.hpp>
#include "../src/home_contact_policy.hpp"
#include "../src/held_start.hpp"
#include "../src/recovery_bounds.hpp"
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/robot_state/conversions.hpp>

void require(bool v, const std::string& message) { if (!v) throw std::runtime_error(message); }
std::string read(const char* p) { std::ifstream f(p); require(bool(f),"model file missing"); return {std::istreambuf_iterator<char>(f),{}}; }
int main(int argc, char** argv) {
  if(argc!=3) return 2;
  rclcpp::init(argc,argv);
  try {
    auto node=rclcpp::Node::make_shared("pinocchio_acceptance");
    auto xml=read(argv[1]); node->declare_parameter("robot_description",xml);
    robot_model_loader::RobotModelLoader::Options opts(xml,read(argv[2])); opts.load_kinematics_solvers=false;
    robot_model_loader::RobotModelLoader models(node,opts);
    auto model=models.getModel(); require(bool(model),"MoveIt model not loaded");
    require(recovery_bounds::allowed(-.028,-.02,0.,3.14),"inward lower recovery rejected");
    require(!recovery_bounds::allowed(-.028,-.03,0.,3.14),"outward lower recovery accepted");
    require(recovery_bounds::allowed(3.16,3.15,0.,3.14),"inward upper recovery rejected");
    require(!recovery_bounds::allowed(3.16,3.17,0.,3.14),"outward upper recovery accepted");
    require(!recovery_bounds::allowed(.01,-.001,0.,3.14),"re-exit after recovery accepted");

    {
      auto measured=moveit::core::RobotState(model);measured.setToDefaultValues();
      measured.setVariablePosition("left_joint2",.1);
      const auto* group=model->getJointModelGroup("left_arm");std::map<std::string,double> held;
      for(const auto& name:group->getVariableNames())held[name]=measured.getVariablePosition(name);
      held["left_joint2"]=.14;
      require(held_start::apply(measured,group,held),"held start rejected");
      require(measured.getVariablePosition("left_joint2")==.14,"supporting target replaced by measured position");
      held["left_joint2"]=-.01;
      require(!held_start::apply(measured,group,held),"invalid HOLD target silently projected");
      require(measured.getVariablePosition("left_joint2")==.14,"failed selection mutated start");
    }
    {
      auto measured=moveit::core::RobotState(model);measured.setToDefaultValues();
      measured.setVariablePosition("right_joint3",.2496553510);
      const auto* group=model->getJointModelGroup("right_arm");std::map<std::string,double> held;
      for(const auto& name:group->getVariableNames())held[name]=measured.getVariablePosition(name);
      held["right_joint3"]=.3016984286;
      require(held_start::apply(measured,group,held,false),"normal MIT load error must not block command-continuous planning");
      require(measured.getVariablePosition("right_joint3")==.3016984286,"retained command changed");
    }
    pluginlib::ClassLoader<planning_interface::PlanningRequestAdapter> adapters("moveit_core","planning_interface::PlanningRequestAdapter");
    auto adapter=adapters.createSharedInstance("rebot_pinocchio_kinematics/MeasuredStartBounds");
    adapter->initialize(node,"");
    auto scene=std::make_shared<planning_scene::PlanningScene>(model);
    for(auto side:{std::string("left"),std::string("right")}) {
      scene->getCurrentStateNonConst().setToDefaultValues();
      scene->getCurrentStateNonConst().setVariablePosition(side+"_joint2",-.03);
      planning_interface::MotionPlanRequest request;request.group_name=side+"_arm";request.start_state.is_diff=true;
      require(adapter->adapt(scene,request).val==moveit_msgs::msg::MoveItErrorCodes::SUCCESS,"small start overrun not projected");
      moveit::core::RobotState projected=scene->getCurrentState();
      moveit::core::robotStateMsgToRobotState(request.start_state,projected);
      require(projected.getVariablePosition(side+"_joint2")==0.,"planning state not on limit");
      require(scene->getCurrentState().getVariablePosition(side+"_joint2")==-.03,"measured scene mutated");
      scene->getCurrentStateNonConst().setVariablePosition(side+"_joint2",-.1);
      request.start_state=moveit_msgs::msg::RobotState();request.start_state.is_diff=true;
      require(adapter->adapt(scene,request).val==moveit_msgs::msg::MoveItErrorCodes::START_STATE_INVALID,"large overrun accepted");
    }
    {
      if(!node->has_parameter("planning_hold_start"))node->declare_parameter("planning_hold_start",true);
      else node->set_parameter(rclcpp::Parameter("planning_hold_start",true));
      auto held_adapter=adapters.createSharedInstance("rebot_pinocchio_kinematics/MeasuredStartBounds");
      held_adapter->initialize(node,"");
      scene->getCurrentStateNonConst().setToDefaultValues();
      scene->getCurrentStateNonConst().setVariablePosition("left_joint2",.1);
      auto pub=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10);
      sensor_msgs::msg::JointState msg;
      for(const auto& name:model->getJointModelGroup("left_arm")->getVariableNames()) {
        msg.name.push_back(name);msg.position.push_back(name=="left_joint2"?.14:scene->getCurrentState().getVariablePosition(name));
      }
      for(int i=0;i<30;++i){msg.header.stamp=node->now();pub->publish(msg);rclcpp::spin_some(node);std::this_thread::sleep_for(std::chrono::milliseconds(10));}
      planning_interface::MotionPlanRequest req;req.group_name="left_arm";req.start_state.is_diff=true;
      require(held_adapter->adapt(scene,req).val==moveit_msgs::msg::MoveItErrorCodes::SUCCESS,"held adapter failed");
      for(const auto& side:{std::string("left"),std::string("right")}) {
        planning_interface::MotionPlanRequest grip;grip.group_name=side+"_gripper";grip.start_state.is_diff=true;
        require(held_adapter->adapt(scene,grip).val==moveit_msgs::msg::MoveItErrorCodes::SUCCESS,"gripper incorrectly requires arm HOLD variables");
        scene->getCurrentStateNonConst().setVariablePosition(side+"_gripper_joint1",-.001);
        require(held_adapter->adapt(scene,grip).val==moveit_msgs::msg::MoveItErrorCodes::START_STATE_INVALID,"invalid gripper bound accepted");
        scene->getCurrentStateNonConst().setVariablePosition(side+"_gripper_joint1",0.);
      }
      auto result=scene->getCurrentState();moveit::core::robotStateMsgToRobotState(req.start_state,result);
      require(result.getVariablePosition("left_joint2")==.14,"physical plan starts at sagged measurement instead of HOLD target");
    }
    pluginlib::ClassLoader<planning_interface::PlanningResponseAdapter> response_plugins("moveit_core","planning_interface::PlanningResponseAdapter");
    auto guard=response_plugins.createSharedInstance("rebot_pinocchio_kinematics/HomeContactValidation");
    guard->initialize(node,"");
    scene->getCurrentStateNonConst().setToDefaultValues();
    std::vector<double> folded{-.0331,0.,.00081,-.000038,-.07474,-.08226};
    scene->getCurrentStateNonConst().setJointGroupPositions("left_arm",folded);
    scene->getCurrentStateNonConst().update();
    scene->getAllowedCollisionMatrixNonConst().setEntry("left_link2","left_link5",true);
    planning_interface::MotionPlanRequest home_req;home_req.group_name="left_arm";home_req.start_state.is_diff=true;
    planning_interface::MotionPlanResponse home_res;
    home_res.error_code=moveit_msgs::msg::MoveItErrorCodes::SUCCESS;
    home_res.trajectory=std::make_shared<robot_trajectory::RobotTrajectory>(model,"left_arm");
    home_res.trajectory->addSuffixWayPoint(scene->getCurrentState(),0.);
    auto next=scene->getCurrentState();next.setVariablePosition("left_joint1",folded[0]+.05);next.update();
    home_res.trajectory->addSuffixWayPoint(next,.5);
    guard->adapt(scene,home_req,home_res);
    require(home_res.error_code.val==moveit_msgs::msg::MoveItErrorCodes::SUCCESS,"non-deepening home path rejected");
    auto original_scene=scene->diff();
    original_scene->getAllowedCollisionMatrixNonConst().setEntry("left_link2","left_link5",false);
    const auto initial_contacts=home_contact::depths(*original_scene,scene->getCurrentState());
    require(!initial_contacts.empty(),"fixture must reproduce folded home overlap");
    bool deeper_found=false;
    for(double d:{-.1,.1,-.2,.2}) {
      auto bad=scene->getCurrentState();bad.setVariablePosition("left_joint5",folded[4]+d);bad.update();
      auto depths=home_contact::depths(*original_scene,bad);
      if(home_contact::allowed(initial_contacts,depths))continue;
      home_res.error_code=moveit_msgs::msg::MoveItErrorCodes::SUCCESS;
      home_res.trajectory=std::make_shared<robot_trajectory::RobotTrajectory>(model,"left_arm");
      home_res.trajectory->addSuffixWayPoint(scene->getCurrentState(),0.);
      home_res.trajectory->addSuffixWayPoint(bad,.5);
      guard->adapt(scene,home_req,home_res);
      require(home_res.error_code.val!=moveit_msgs::msg::MoveItErrorCodes::SUCCESS && !home_res.trajectory,"unsafe contact path accepted");
      deeper_found=true;break;
    }
    require(deeper_found,"missing unsafe-contact fixture");
    home_res.error_code=moveit_msgs::msg::MoveItErrorCodes::SUCCESS;
    // A jump from the measured start cannot bypass the response validator.
    home_res.trajectory=std::make_shared<robot_trajectory::RobotTrajectory>(model,"left_arm");
    home_res.trajectory->addSuffixWayPoint(next,0.);
    guard->adapt(scene,home_req,home_res);
    require(home_res.error_code.val!=moveit_msgs::msg::MoveItErrorCodes::SUCCESS && !home_res.trajectory,"mismatched path start accepted");
    pluginlib::ClassLoader<kinematics::KinematicsBase> plugins("moveit_core","kinematics::KinematicsBase");
    double worst_ms=0; int cases=0;
    for(auto side:{std::string("left"),std::string("right")}) {
      auto solver=plugins.createSharedInstance("rebot_pinocchio_kinematics/PinocchioIK");
      auto group=model->getJointModelGroup(side+"_arm");
      require(solver->initialize(node,*model,side+"_arm",side+"_base_link",{side+"_tcp"},.005),"initialize");
      require(solver->getJointNames()==group->getActiveJointModelNames(),"joint ordering");
      moveit::core::RobotState state(model); state.setToDefaultValues();
      for(int n=0;n<41;++n) {
        state.setToDefaultValues(group,(n==0 || n>=31)?"home":"seeed_demo");
        std::vector<double> q; state.copyJointGroupPositions(group,q);
        if(n>0 && n<31) for(size_t j=0;j<q.size();++j) q[j]+=.08*std::sin(n*.7+j);
        if(n>=31) { q[1]=.002*(n-30); q[2]=.004*(n-30); }
        state.setJointGroupPositions(group,q);state.update();
        auto expected=(state.getGlobalLinkTransform(side+"_base_link").inverse()*state.getGlobalLinkTransform(side+"_tcp"));
        std::vector<geometry_msgs::msg::Pose> poses;
        require(solver->getPositionFK({side+"_tcp"},q,poses),"FK failed");
        Eigen::Isometry3d actual; tf2::fromMsg(poses[0],actual);
        require((actual.matrix()-expected.matrix()).norm()<1e-9,"Pinocchio/MoveIt FK mismatch");
        auto seed=q; if(n>0 && n<31) for(auto& x:seed)x+=.015;
        if(n>=31) seed.assign(6,0.);
        std::vector<double> result; moveit_msgs::msg::MoveItErrorCodes error;
        auto start=std::chrono::steady_clock::now();
        require(solver->searchPositionIK(poses[0],seed,.005,result,error),"IK convergence within Servo budget");
        double elapsed=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
        worst_ms=std::max(worst_ms,elapsed);
        require(error.val==error.SUCCESS,"IK error code");
        state.setJointGroupPositions(group,result);state.update();
        require(state.satisfiesBounds(group),"IK limits");
        auto reached=(state.getGlobalLinkTransform(side+"_base_link").inverse()*state.getGlobalLinkTransform(side+"_tcp"));
        require((reached.translation()-expected.translation()).norm()<1e-4,"IK position error");
        require(Eigen::AngleAxisd(reached.rotation().transpose()*expected.rotation()).angle()<1e-4,"IK rotation error");
        if(n==1) {
          auto reject=[](const auto&,const auto&,auto& err){err.val=err.GOAL_IN_COLLISION;};
          require(!solver->searchPositionIK(poses[0],seed,.005,result,reject,error),"callback ignored");
          require(!solver->searchPositionIK(poses[0],seed,.005,std::vector<double>(6,1e-7),result,error),"consistency ignored");
          auto bad=poses[0];bad.position.x=20;
          require(!solver->searchPositionIK(bad,seed,.005,result,error),"unreachable accepted");
          bad=poses[0];bad.position.x=std::numeric_limits<double>::quiet_NaN();
          require(!solver->searchPositionIK(bad,seed,.005,result,error),"NaN accepted");
          bad=poses[0];bad.orientation.x=0;bad.orientation.y=0;bad.orientation.z=0;bad.orientation.w=0;
          require(!solver->searchPositionIK(bad,seed,.005,result,error),"zero quaternion accepted");
          require(!solver->searchPositionIK(poses[0],std::vector<double>(3,0),.005,result,error),"wrong seed size accepted");
          auto outside=seed; outside[1]=std::numeric_limits<double>::quiet_NaN();
          require(!solver->searchPositionIK(poses[0],outside,.005,result,error),"non-finite seed accepted");
          require(!solver->searchPositionIK(poses[0],seed,0,result,error),"zero timeout accepted");
        }
        ++cases;
      }
      // A 10 ms servo step must make bounded progress when the exact goal
      // needs more than one step; planning queries still demand exact IK.
      std::vector<double> zero(6,0.), goal_q{0.,.04,.08,0.,0.,0.};
      std::vector<geometry_msgs::msg::Pose> target;
      require(solver->getPositionFK({side+"_tcp"},goal_q,target),"bounded target FK");
      std::vector<double> result, step_limits(6,.01);
      moveit_msgs::msg::MoveItErrorCodes error;
      auto measured_seed=zero;measured_seed[1]=-.03;
      require(solver->searchPositionIK(target[0],measured_seed,.02,result,error),"planning IK rejects measured seed just below lower bound");
      state.setJointGroupPositions(group,result);
      require(state.satisfiesBounds(group),"projected planning seed produced out-of-range output");
      require(measured_seed[1]==-.03,"IK changed caller's measured seed");
      require(!solver->searchPositionIK(target[0],measured_seed,.005,step_limits,result,error),"bounded servo query changed seed handling");
      require(!solver->searchPositionIK(target[0],zero,.005,step_limits,result,error),"exact query accepted partial IK");
      kinematics::KinematicsQueryOptions approximate;
      approximate.return_approximate_solution=true;
      require(solver->searchPositionIK(target[0],zero,.005,step_limits,result,error,approximate),"bounded approximate home progress");
      require(result[1]>0 || result[2]>0,"home did not move into legal range");
      for(double x:result) require(std::isfinite(x) && std::abs(x)<=.010000001,"approximate step bound");
      auto reject=[](const auto&,const auto&,auto& err){err.val=err.GOAL_IN_COLLISION;};
      require(!solver->searchPositionIK(target[0],zero,.005,step_limits,result,reject,error,approximate),"approximate callback ignored");
      // Rotation-only from folded home must not buy angular progress with TCP drift.
      // Repeat feedback updates: a per-tick allowance must not accumulate either.
      std::vector<geometry_msgs::msg::Pose> home_pose;
      require(solver->getPositionFK({side+"_tcp"},zero,home_pose),"rotation home FK");
      Eigen::Isometry3d home_tf;tf2::fromMsg(home_pose[0],home_tf);
      auto rotated=home_tf;
      rotated.linear()=Eigen::AngleAxisd(-.2617993877991494,Eigen::Vector3d::UnitY()).toRotationMatrix()*home_tf.rotation();
      auto rotation_goal=tf2::toMsg(rotated);
      auto current=zero;
      for(int tick=0;tick<100;++tick) {
        if(solver->searchPositionIK(rotation_goal,current,.005,std::vector<double>(6,.02),result,error,approximate))current=result;
        std::vector<geometry_msgs::msg::Pose> actual_pose;
        require(solver->getPositionFK({side+"_tcp"},current,actual_pose),"rotation result FK");
        Eigen::Isometry3d actual;tf2::fromMsg(actual_pose[0],actual);
        require((actual.translation()-home_tf.translation()).norm()<=1.00001e-4,"rotation-only approximate IK displaced TCP");
      }
      // Return to a reachable target without needing a process/reset or new seed.
      rotated.linear()=Eigen::AngleAxisd(.2617993877991494,Eigen::Vector3d::UnitY()).toRotationMatrix()*home_tf.rotation();
      rotation_goal=tf2::toMsg(rotated);
      for(int tick=0;tick<100;++tick)
        if(solver->searchPositionIK(rotation_goal,current,.005,std::vector<double>(6,.02),result,error,approximate))current=result;
      std::vector<geometry_msgs::msg::Pose> recovered;
      require(solver->getPositionFK({side+"_tcp"},current,recovered),"recovery FK");
      Eigen::Isometry3d recovery;tf2::fromMsg(recovered[0],recovery);
      require((recovery.translation()-rotated.translation()).norm()<=1.00001e-4,"rotation recovery position");
      require(Eigen::AngleAxisd(recovery.rotation().transpose()*rotated.rotation()).angle()<1e-3,"rotation recovery orientation");

    }
    std::cout<<"PASS: "<<cases<<" FK/IK cases, both bases; callback, consistency, invalid inputs. Worst IK "<<worst_ms<<" ms\n";
    rclcpp::shutdown(); return 0;
  } catch(const std::exception& e) {std::cerr<<"FAIL: "<<e.what()<<"\n";rclcpp::shutdown();return 1;}
}
