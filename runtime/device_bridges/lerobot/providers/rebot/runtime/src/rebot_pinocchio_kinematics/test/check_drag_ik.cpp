#include <fstream>
#include <iostream>
#include <rclcpp/rclcpp.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/robot_state/robot_state.hpp>
#include <moveit/kinematics_base/kinematics_base.hpp>
#include <pluginlib/class_loader.hpp>
#include <tf2_eigen/tf2_eigen.hpp>
void check(bool ok,const std::string& message){if(!ok)throw std::runtime_error(message);}
std::string read(const char* path){std::ifstream f(path);check(bool(f),"model file missing");return {std::istreambuf_iterator<char>(f),{}};}
int main(int argc,char** argv){
 if(argc!=3 && argc!=4)return 2;const bool kdl=argc==4;rclcpp::init(argc,argv);
 try {
  auto node=rclcpp::Node::make_shared("drag_ik_test",rclcpp::NodeOptions().parameter_overrides({rclcpp::Parameter("robot_description_kinematics.left_arm.position_only_ik",true),rclcpp::Parameter("robot_description_kinematics.right_arm.position_only_ik",true)}));auto xml=read(argv[1]);node->declare_parameter("robot_description",xml);
  robot_model_loader::RobotModelLoader::Options options(xml,read(argv[2]));options.load_kinematics_solvers=false;
  robot_model_loader::RobotModelLoader loader(node,options);auto model=loader.getModel();check(bool(model),"model");
  pluginlib::ClassLoader<kinematics::KinematicsBase> plugins("moveit_core","kinematics::KinematicsBase");
  for(const std::string side:{"left","right"}){
   node->declare_parameter("robot_description_kinematics."+side+"_arm.rviz_position_priority",true);
   auto solver=plugins.createSharedInstance(kdl?"kdl_kinematics_plugin/KDLKinematicsPlugin":"rebot_pinocchio_kinematics/PinocchioIK");
   check(solver->initialize(node,*model,side+"_arm",side+"_base_link",{side+"_tcp"},.005),"initialize");
   const std::vector<double> seed{0.,.1,.1,0.,0.,0.};std::vector<geometry_msgs::msg::Pose> initial;
   check(solver->getPositionFK({side+"_tcp"},seed,initial),"seed FK");
   for(const std::vector<double> goal: {std::vector<double>{0.,.4,.5,0.,.2,0.},std::vector<double>{.3,.6,.8,.2,.3,.1},std::vector<double>{-.3,.7,.6,-.3,-.2,.1},std::vector<double>{0.,2.4,.5,0.,0.,0.},std::vector<double>{0.,.2,3.3,0.,0.,0.}}){
    std::vector<geometry_msgs::msg::Pose> target;check(solver->getPositionFK({side+"_tcp"},goal,target),"target FK");
    target[0].orientation=initial[0].orientation; // Translation drag retains old marker orientation.
    kinematics::KinematicsQueryOptions approximate;approximate.return_approximate_solution=!kdl;
    std::vector<double> result;moveit_msgs::msg::MoveItErrorCodes error;
    check(solver->searchPositionIK(target[0],seed,.05,result,error,approximate),"translation query rejected");
    std::vector<geometry_msgs::msg::Pose> reached;check(solver->getPositionFK({side+"_tcp"},result,reached),"result FK");
    Eigen::Isometry3d actual,wanted;tf2::fromMsg(reached[0],actual);tf2::fromMsg(target[0],wanted);
    double mm=1000*(actual.translation()-wanted.translation()).norm();
    std::cout<<side<<" translation error_mm="<<mm<<"\n";
    check(mm<=.101,"translation must reach position with free orientation");
    moveit::core::RobotState state(model);state.setToDefaultValues();state.setJointGroupPositions(side+"_arm",result);
    check(state.satisfiesBounds(model->getJointModelGroup(side+"_arm")),"joint bounds");
    auto reject=[](const auto&,const auto&,auto& err){err.val=err.GOAL_IN_COLLISION;};
    check(!solver->searchPositionIK(target[0],seed,.05,result,reject,error,approximate),"callback ignored");
   }
   if(kdl)continue;
   // Exact requests (planning/grasping) must still match the complete pose.
   std::vector<geometry_msgs::msg::Pose> exact_goal;
   check(solver->getPositionFK({side+"_tcp"},{0.,.4,.5,.2,.2,0.},exact_goal),"exact FK");
   std::vector<double> exact_result;moveit_msgs::msg::MoveItErrorCodes exact_error;
   check(solver->searchPositionIK(exact_goal[0],seed,.05,exact_result,exact_error),"exact planning query");
   std::vector<geometry_msgs::msg::Pose> exact_reached;
   check(solver->getPositionFK({side+"_tcp"},exact_result,exact_reached),"exact result FK");
   Eigen::Isometry3d exact_actual,exact_wanted;tf2::fromMsg(exact_reached[0],exact_actual);tf2::fromMsg(exact_goal[0],exact_wanted);
   check((exact_actual.translation()-exact_wanted.translation()).norm()<.000101,"exact position");
   check(Eigen::AngleAxisd(exact_actual.rotation().transpose()*exact_wanted.rotation()).angle()<.000101,"exact orientation relaxed");
   auto unreachable=initial[0];unreachable.position.x=20.;
   kinematics::KinematicsQueryOptions drag;drag.return_approximate_solution=true;
   check(!solver->searchPositionIK(unreachable,seed,.02,exact_result,exact_error,drag),"unreachable drag returned distant partial");
   // Rotation rings still solve orientation while keeping the TCP in place.
   auto target=initial[0];Eigen::Isometry3d goal;tf2::fromMsg(target,goal);
   goal.linear()=goal.linear()*Eigen::AngleAxisd(.05,Eigen::Vector3d::UnitZ()).toRotationMatrix();target=tf2::toMsg(goal);
   kinematics::KinematicsQueryOptions approximate;approximate.return_approximate_solution=true;
   std::vector<double> result;moveit_msgs::msg::MoveItErrorCodes error;
   check(solver->searchPositionIK(target,seed,.05,result,error,approximate),"rotation query");
   std::vector<geometry_msgs::msg::Pose> reached;check(solver->getPositionFK({side+"_tcp"},result,reached),"rotation FK");
   Eigen::Isometry3d actual;tf2::fromMsg(reached[0],actual);
   check((actual.translation()-goal.translation()).norm()<=.000101,"rotation displaced TCP");
   check(Eigen::AngleAxisd(actual.rotation().transpose()*goal.rotation()).angle()<.049,"rotation did not improve");
  }
  std::cout<<(kdl?"PASS: official KDL reference translation, bounds and callback\n":"PASS: both arms translation, bounds, callback and rotation rings\n");
  rclcpp::shutdown();return 0;
 }catch(const std::exception& e){std::cerr<<"FAIL: "<<e.what()<<"\n";rclcpp::shutdown();return 1;}
}
