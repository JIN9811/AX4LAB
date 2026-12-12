#include "rebot_rviz_controls/home_goal_sync.hpp"
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <rclcpp/rclcpp.hpp>
#include <QJsonArray>
#include <fstream>
#include <iostream>
#include <stdexcept>
void check(bool value,const char* what){if(!value)throw std::runtime_error(what);}
std::string read(const char* path){std::ifstream f(path);return {std::istreambuf_iterator<char>(f),{}};}
QJsonObject status(double now,QJsonArray sides,double completed,bool busy=true,double started=1.) {
 return {{"timestamp",now},{"busy",busy},{"phase",busy?"RETURN_HOME":"HOME_DONE"},
         {"home_completion",QJsonObject{{"started_at",started},{"completed_at",completed},{"sides",sides}}}};
}
int main(int argc,char** argv) {
 if(argc!=3)return 2;rclcpp::init(argc,argv);
 try {
  rebot_rviz_controls::HomeGoalSync sync;
  check(sync.consume(status(10.,{"left"},9.),10.).empty(),"old completion acted on panel open");
  check(sync.consume(status(10.1,{"left","right"},9.),10.1).empty(),"retained completion overwrote user goal");
  check(sync.consume(status(10.2,{"left"},10.15,true,10.),10.2)==QStringList{"left"},"external home completion not synchronized");
  check(sync.consume(status(10.3,{"left"},10.15,true,10.),10.3).empty(),"duplicate completion overwrote goal again");
  check(sync.consume(status(10.4,{"left","right"},10.35,false,10.),10.4)==QStringList{"right"},"second arm completion changed already synchronized goal");
  check(sync.consume(status(20.1,{"left"},20.05,false,20.),20.1)==QStringList{"left"},"next menu/CLI home not synchronized");
  check(sync.consume(status(20.2,{"right"},20.3,false,20.),20.2).empty(),"future completion accepted");
  check(sync.consume(status(20.2,{"right"},20.1,false,20.),23.).empty(),"stale status accepted");
  check(sync.consume(status(23.,{"unknown"},22.,false,21.),23.).empty(),"unknown arm completion accepted");
  check(sync.consume(status(24.,{"right"},23.,false,24.),24.).empty(),"completion before request accepted");
  check(sync.consume(status(30.2,{"left"},30.15,false,30.),30.2)==QStringList{"left"},"successful first arm lost on second-arm failure");
  check(sync.consume(status(31.,{"left"},30.15,false,30.),31.).empty(),"failed arm or old completion changed goals");
  rebot_rviz_controls::HomeGoalSync empty_baseline;
  check(empty_baseline.consume(status(40.,{},0.),40.).empty(),"initial empty status changed goals");
  check(empty_baseline.consume(status(41.,{"right"},39.,false,38.),41.).empty(),"delayed pre-start completion accepted");
  check(empty_baseline.consume(status(42.,{"right"},41.9,false,41.),42.)==QStringList{"right"},"first new completion after empty baseline ignored");
  auto n=rclcpp::Node::make_shared("check_home_goal_state");
  robot_model_loader::RobotModelLoader::Options opts(read(argv[1]),read(argv[2]));opts.load_kinematics_solvers=false;
  robot_model_loader::RobotModelLoader loader(n,opts);auto model=loader.getModel();check(bool(model),"model missing");
  moveit::core::RobotState goal(model);goal.setToDefaultValues();
  for(auto side:{"left","right"})for(int i=1;i<=6;++i)goal.setVariablePosition(std::string(side)+"_joint"+std::to_string(i),.4);
  goal.setVariablePosition("right_joint2",-.03077772479722756);
  goal.setVariablePosition("left_gripper_joint1",.02);goal.setVariablePosition("right_gripper_joint1",.03);
  check(rebot_rviz_controls::resetHomeGoal(goal,{"right"}),"right reset failed");
  for(int i=1;i<=6;++i){check(goal.getVariablePosition("right_joint"+std::to_string(i))==0.,"stale right goal retained");check(goal.getVariablePosition("left_joint"+std::to_string(i))==.4,"left user goal overwritten");}
  check(goal.getVariablePosition("left_gripper_joint1")==.02 && goal.getVariablePosition("right_gripper_joint1")==.03,"gripper goal overwritten");
  check(rebot_rviz_controls::resetHomeGoal(goal,{"left","right"}),"both reset failed");
  for(auto side:{"left","right"})for(int i=1;i<=6;++i)check(goal.getVariablePosition(std::string(side)+"_joint"+std::to_string(i))==0.,"home goal not zero");
  check(!rebot_rviz_controls::resetHomeGoal(goal,{"unknown"}),"invalid selection accepted");
  std::map<std::string,double> positions;
  for(int i=1;i<=6;++i)positions["right_joint"+std::to_string(i)]=.2;
  positions["right_gripper_joint1"]=positions["right_gripper_joint2"]=.023;
  check(rebot_rviz_controls::followMeasuredGoal(goal,"right",positions),"grasp did not update right query goal");
  check(goal.getVariablePosition("right_joint2")==.2 && goal.getVariablePosition("right_gripper_joint1")==.023,"measured right joints missing");
  check(goal.getVariablePosition("left_joint2")==0. && goal.getVariablePosition("left_gripper_joint1")==.02,"idle left goal changed");
  positions["right_gripper_joint1"]=positions["right_gripper_joint2"]=.051;
  check(rebot_rviz_controls::followMeasuredGoal(goal,"right",positions),"open rail projection not applied");
  check(goal.getVariablePosition("right_gripper_joint1")==model->getVariableBounds("right_gripper_joint1").max_position_,
        "measured noise exceeded the display model rail");
  positions.erase("right_joint6");
  check(!rebot_rviz_controls::followMeasuredGoal(goal,"right",positions),"incomplete feedback changed query goal");
  std::cout<<"PASS scoped home goals, partial success, stale/duplicate/future status, rejection and unchanged grippers\n";
 }catch(const std::exception&e){std::cerr<<e.what()<<'\n';rclcpp::shutdown();return 1;}
 rclcpp::shutdown();
}
