#include <rclcpp/rclcpp.hpp>
#include <moveit/warehouse/state_storage.hpp>
#include <warehouse_ros/database_loader.h>
#include <nlohmann/json.hpp>
#include <fstream>
int main(int argc,char** argv) {
  if(argc!=3)return 2;
  rclcpp::init(argc,argv);auto node=std::make_shared<rclcpp::Node>("warehouse_fixture");
  node->declare_parameter("warehouse_plugin","warehouse_ros_sqlite::DatabaseConnection");
  node->declare_parameter("warehouse_host",std::string(argv[1]));node->declare_parameter("warehouse_port",0);
  warehouse_ros::DatabaseLoader loader(node);auto database=loader.loadDatabase();database->setParams(argv[1],0);
  if(!database->connect())return 3;
  std::ifstream file(argv[2]);auto j=nlohmann::json::parse(file);
  moveit_msgs::msg::RobotState state;state.joint_state.name=j.at("names").get<std::vector<std::string>>();state.joint_state.position=j.at("positions").get<std::vector<double>>();
  moveit_warehouse::RobotStateStorage storage(database);storage.addRobotState(state,j.value("state_name",std::string("saved_full")),"bt_teaching_fixture");
  rclcpp::shutdown();
}
