#include "../src/home_contact_validation.cpp"
#include <urdf_parser/urdf_parser.h>
#include <srdfdom/model.h>
#include <sys/resource.h>
#include <unistd.h>
#include <iostream>
int main(int argc,char**argv){
 if(geteuid()==0){std::cerr<<"SKIP: run as a non-root user so RLIMIT_NPROC is effective\n";return 77;}
 rclcpp::init(argc,argv);
 auto node=rclcpp::Node::make_shared("parallel_contact_failure");
 auto urdf=urdf::parseURDF(R"(<robot name="failure"><link name="base"/><link name="tip"><collision><geometry><sphere radius="0.1"/></geometry></collision></link><joint name="joint" type="prismatic"><parent link="base"/><child link="tip"/><axis xyz="1 0 0"/><limit lower="-2" upper="2" effort="10" velocity="1"/></joint></robot>)");
 auto srdf=std::make_shared<srdf::Model>();srdf->initString(*urdf,"<robot name='failure'><group name='arm'><joint name='joint'/></group></robot>");
 auto model=std::make_shared<moveit::core::RobotModel>(urdf,srdf);
 auto scene=std::make_shared<planning_scene::PlanningScene>(model);auto start=scene->getCurrentState(),goal=start;goal.setVariablePosition("joint",.4);goal.update();
 planning_interface::MotionPlanRequest req;req.group_name="arm";moveit::core::robotStateToRobotStateMsg(start,req.start_state);
 planning_interface::MotionPlanResponse res;res.error_code=moveit_msgs::msg::MoveItErrorCodes::SUCCESS;res.trajectory=std::make_shared<robot_trajectory::RobotTrajectory>(model,"arm");res.trajectory->addSuffixWayPoint(start,0.);res.trajectory->addSuffixWayPoint(goal,1.);
 rebot_pinocchio_kinematics::HomeContactValidation guard;guard.initialize(node,"");
 struct rlimit before{};if(getrlimit(RLIMIT_NPROC,&before))return 2;auto limited=before;limited.rlim_cur=0;
 if(setrlimit(RLIMIT_NPROC,&limited))return 2;
 bool escaped=false;try{guard.adapt(scene,req,res);}catch(const std::exception&){escaped=true;}
 setrlimit(RLIMIT_NPROC,&before);
 bool pass=!escaped&&res.error_code.val==moveit_msgs::msg::MoveItErrorCodes::INVALID_MOTION_PLAN&&!res.trajectory;
 std::cout<<(pass?"PASS":"FAIL")<<" worker allocation failure clears success and trajectory\n";
 rclcpp::shutdown();return pass?0:1;
}
