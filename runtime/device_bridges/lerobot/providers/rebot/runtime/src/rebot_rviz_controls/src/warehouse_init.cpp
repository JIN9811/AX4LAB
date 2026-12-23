// Initialize SQLite's lazy metadata columns through the public warehouse API.
// Without these columns, deleting/replacing a scene before saving its first
// query/result can fail (moveit/moveit2#3607). No robot topics or actions used.
#include <rclcpp/rclcpp.hpp>
#include <warehouse_ros/database_loader.h>
#include <moveit/warehouse/state_storage.hpp>
#include <moveit/warehouse/constraints_storage.hpp>
#include <moveit/warehouse/planning_scene_storage.hpp>
#include <chrono>
#include <iostream>
#include <unistd.h>

using Connection = warehouse_ros::DatabaseConnection::Ptr;
template<class Message>
void initialize(const Connection& db, const std::string& database,
                const std::string& collection, std::initializer_list<std::string> keys) {
  auto messages = db->openCollectionPtr<Message>(database, collection);
  const auto token = "__rebot_schema_" + std::to_string(getpid()) + "_" +
      std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
  auto metadata = messages->createMetadata();
  auto query = messages->createQuery();
  for (const auto& key : keys) { metadata->append(key, token); query->append(key, token); }
  messages->insert(Message{}, metadata);
  if (messages->removeMessages(query) != 1)
    throw std::runtime_error("Warehouse schema probe cleanup failed: " + collection);
}
int main(int argc, char** argv) {
  rclcpp::init(argc, argv);
  try {
    auto node = rclcpp::Node::make_shared("rebot_warehouse_init",
        rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
    if (node->get_parameter("warehouse_plugin").as_string() != "warehouse_ros_sqlite::DatabaseConnection")
      throw std::runtime_error("Schema initialization is only for the SQLite warehouse");
    warehouse_ros::DatabaseLoader loader(node);
    auto db = loader.loadDatabase();
    db->setParams(node->get_parameter("warehouse_host").as_string(), 0);
    if (!db->connect()) throw std::runtime_error("Cannot connect to SQLite warehouse");
    using S = moveit_warehouse::RobotStateStorage;
    using P = moveit_warehouse::PlanningSceneStorage;
    using C = moveit_warehouse::ConstraintsStorage;
    initialize<moveit_msgs::msg::Constraints>(db,C::DATABASE_NAME,"constraints",{C::CONSTRAINTS_ID_NAME,C::CONSTRAINTS_GROUP_NAME,C::ROBOT_NAME});
    initialize<moveit_msgs::msg::RobotState>(db,S::DATABASE_NAME,"robot_states",{S::STATE_NAME,S::ROBOT_NAME});
    initialize<moveit_msgs::msg::PlanningScene>(db,P::DATABASE_NAME,"planning_scene",{P::PLANNING_SCENE_ID_NAME});
    initialize<moveit_msgs::msg::MotionPlanRequest>(db,P::DATABASE_NAME,"motion_plan_request",{P::PLANNING_SCENE_ID_NAME,P::MOTION_PLAN_REQUEST_ID_NAME});
    initialize<moveit_msgs::msg::RobotTrajectory>(db,P::DATABASE_NAME,"robot_trajectory",{P::PLANNING_SCENE_ID_NAME,P::MOTION_PLAN_REQUEST_ID_NAME});
    std::cout << "SQLite warehouse ready; existing states and scenes preserved" << std::endl;
  } catch (const std::exception& e) {
    std::cerr << e.what() << std::endl; rclcpp::shutdown(); return 1;
  }
  rclcpp::shutdown();return 0;
}
