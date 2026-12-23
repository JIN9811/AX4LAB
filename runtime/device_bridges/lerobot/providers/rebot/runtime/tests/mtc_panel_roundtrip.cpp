#include <rclcpp/rclcpp.hpp>
#include <moveit/robot_model_loader/robot_model_loader.h>
#include <moveit/planning_scene/planning_scene.h>
#include <moveit/visualization_tools/display_solution.h>
#include <fstream>
using Solution = moveit_task_constructor_msgs::msg::Solution;
void save(const Solution& msg,const std::string& path){
 rclcpp::Serialization<Solution> s;rclcpp::SerializedMessage data;s.serialize_message(&msg,&data);
 const auto& r=data.get_rcl_serialized_message();std::ofstream f(path,std::ios::binary);f.write((const char*)r.buffer,r.buffer_length);
}
int main(int argc,char**argv){
 rclcpp::init(argc,argv);auto n=std::make_shared<rclcpp::Node>("mtc_panel_roundtrip",rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
 robot_model_loader::RobotModelLoader loader(n,"robot_description",false);auto model=loader.getModel();
 auto sub=n->create_subscription<Solution>("/solution",rclcpp::QoS(1).transient_local(),[&](Solution::ConstSharedPtr msg){
 auto scene=std::make_shared<planning_scene::PlanningScene>(model);
 auto clean=*msg;for(auto& st:clean.sub_trajectory)st.info.markers.clear();
 moveit_rviz_plugin::DisplaySolution displayed;displayed.setFromMessage(scene,clean);Solution output;displayed.fillMessage(output);
 save(*msg,"/workspace/.runtime/mtc-build/published.cdr");save(output,"/workspace/.runtime/mtc-build/panel.cdr");
 RCLCPP_INFO(n->get_logger(),"Saved actual RViz DisplaySolution roundtrip; no action sent");rclcpp::shutdown();});
 rclcpp::spin(n);
}
