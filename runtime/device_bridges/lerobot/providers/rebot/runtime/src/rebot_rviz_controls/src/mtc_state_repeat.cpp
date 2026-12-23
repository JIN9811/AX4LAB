// Native MTC plan/introspection only. Execution requires the user's panel Exec.
#include <rclcpp/rclcpp.hpp>
#include <moveit/task_constructor/task.h>
#include <moveit/task_constructor/stages/fixed_state.h>
#include <moveit/task_constructor/stages/move_to.h>
#include <moveit/task_constructor/solvers/pipeline_planner.h>
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/warehouse/state_storage.hpp>
#include <warehouse_ros/database_loader.h>
#include <moveit_msgs/srv/get_planning_scene.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <iomanip>
#include <cmath>
#include <fstream>
#include <thread>
#include <mutex>
#include <atomic>
#include <filesystem>

namespace mtc=moveit::task_constructor;
using Trigger=std_srvs::srv::Trigger;
class Prepare {
 public:
  rclcpp::Node::SharedPtr node;
  std::unique_ptr<mtc::Task> task;
  std::mutex mutex,build_mutex;
  sensor_msgs::msg::JointState held;
  std::chrono::steady_clock::time_point received{};
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr sub;
  rclcpp::Service<Trigger>::SharedPtr service;
  rclcpp::Client<moveit_msgs::srv::GetPlanningScene>::SharedPtr scene_client;
  rclcpp::CallbackGroup::SharedPtr callbacks;
  Prepare(rclcpp::Node::SharedPtr n):node(n) {
    callbacks=node->create_callback_group(rclcpp::CallbackGroupType::Reentrant);
    sub=node->create_subscription<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10,[this](sensor_msgs::msg::JointState::ConstSharedPtr msg){
      std::lock_guard<std::mutex> lock(mutex);held=*msg;received=std::chrono::steady_clock::now();});
    scene_client=node->create_client<moveit_msgs::srv::GetPlanningScene>("/get_planning_scene",rclcpp::ServicesQoS(),callbacks);
    service=node->create_service<Trigger>("/mtc_repeat/prepare",[this](const Trigger::Request::SharedPtr, Trigger::Response::SharedPtr response){
      try{build();response->success=true;response->message="Select State 1 <-> State 2 (10 min) solution, then MTC Exec";}
      catch(const std::exception& e){response->message=e.what();RCLCPP_ERROR(node->get_logger(),"%s",e.what());}
    },rclcpp::ServicesQoS(),callbacks);
  }
  void build() {
    std::unique_lock<std::mutex> building(build_mutex,std::try_to_lock);
    if(!building.owns_lock())throw std::runtime_error("Task preparation already running");
    auto fresh=std::make_unique<mtc::Task>();fresh->stages()->setName("State 1 <-> State 2 | 10 min");
    fresh->loadRobotModel(node);
    warehouse_ros::DatabaseLoader loader(node);auto db=loader.loadDatabase();
    db->setParams(node->get_parameter("warehouse_host").as_string(),0);
    if(!db->connect())throw std::runtime_error("Cannot connect to state database");
    moveit_warehouse::RobotStateStorage storage(db);
    const auto* group=fresh->getRobotModel()->getJointModelGroup("both_arms");
    if(!group || group->getVariableCount()!=12)throw std::runtime_error("Expected both_arms with 12 variables");
    std::vector<std::map<std::string,double>> targets;
    for(const auto& name:{"dual_rebot_rs_state_0000","dual_rebot_rs_state_0001"}) {
      moveit_warehouse::RobotStateWithMetadata saved;
      if(!storage.getRobotState(saved,name,fresh->getRobotModel()->getName()))throw std::runtime_error(std::string("Stored state missing: ")+name);
      std::map<std::string,double> all,selected;
      if(saved->joint_state.name.size()!=saved->joint_state.position.size())throw std::runtime_error("Malformed saved state");
      for(size_t i=0;i<saved->joint_state.name.size();++i)all[saved->joint_state.name[i]]=saved->joint_state.position[i];
      for(const auto& joint:group->getVariableNames()) {
        if(!all.count(joint)||!std::isfinite(all.at(joint)))throw std::runtime_error("Stored state missing joint "+joint);
        selected[joint]=all.at(joint);
      }
      targets.push_back(selected);
    }
    if(!scene_client->wait_for_service(std::chrono::seconds(10)))throw std::runtime_error("Planning scene unavailable");
    auto request=std::make_shared<moveit_msgs::srv::GetPlanningScene::Request>();request->components.components=1023;
    auto result=scene_client->async_send_request(request);
    if(result.wait_for(std::chrono::seconds(10))!=std::future_status::ready)throw std::runtime_error("Planning scene timed out");
    auto scene=std::make_shared<planning_scene::PlanningScene>(fresh->getRobotModel());
    scene->setPlanningSceneMsg(result.get()->scene);
    {
      std::lock_guard<std::mutex> lock(mutex);
      if(std::chrono::steady_clock::now()-received>std::chrono::seconds(1))throw std::runtime_error("Fresh retained motor targets unavailable; preparation sends no motion");
      std::map<std::string,double> values;
      for(size_t i=0;i<held.name.size()&&i<held.position.size();++i)values[held.name[i]]=held.position[i];
      for(const auto& joint:group->getVariableNames()) {
        if(!values.count(joint)||!std::isfinite(values[joint]))throw std::runtime_error("Missing retained joint "+joint);
        scene->getCurrentStateNonConst().setVariablePosition(joint,values[joint]);
      }
      scene->getCurrentStateNonConst().update();
    }
    auto initial=std::make_unique<mtc::stages::FixedState>("Current retained target");initial->setState(scene);fresh->add(std::move(initial));
    auto planner=std::make_shared<mtc::solvers::PipelinePlanner>(node,"ompl","RRTConnect");
    planner->setProperty("goal_joint_tolerance",1e-8);
    planner->setProperty("max_velocity_scaling_factor",1.0);planner->setProperty("max_acceleration_scaling_factor",1.0);
    for(size_t i:{0,1,0}) {
      auto stage=std::make_unique<mtc::stages::MoveTo>(i==0?"State 1 (0000)":"State 2 (0001)",planner);
      stage->setGroup("both_arms");stage->setGoal(targets[i]);stage->setTimeout(5.);fresh->add(std::move(stage));
    }
    if(!fresh->plan(1)||fresh->solutions().empty())throw std::runtime_error("MTC could not plan both states; inspect task failures");
    moveit_task_constructor_msgs::msg::TaskDescription description;
    fresh->introspection().fillTaskDescription(description);

    const std::string path="/workspace/.runtime/planning/mtc-repeat.json";
    std::ofstream(path+".tmp")<<"{\"task_id\":"<<std::quoted(description.task_id)<<",\"duration_s\":600}";std::filesystem::rename(path+".tmp",path);
    task=std::move(fresh);
    task->introspection().publishSolution(*task->solutions().front());
    RCLCPP_INFO(node->get_logger(),"MTC repeat prepared. No motion sent. Select full solution and press MTC Exec.");
  }
};
int main(int argc,char** argv) {
  rclcpp::init(argc,argv);
  auto node=rclcpp::Node::make_shared("mtc_repeat_prepare",rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
  Prepare prepare(node);rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(),4);executor.add_node(node);
  std::thread spin([&]{executor.spin();});
  const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(60);
  while(rclcpp::ok() && std::chrono::steady_clock::now()<deadline) {
    bool ready;
    {std::lock_guard<std::mutex> lock(prepare.mutex);ready=std::chrono::steady_clock::now()-prepare.received<std::chrono::seconds(1);}
    if(ready)break;
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
  }
  try {prepare.build();}catch(const std::exception& e){RCLCPP_WARN(node->get_logger(),"Preparation pending: %s. Call /mtc_repeat/prepare after setup.",e.what());}
  spin.join();rclcpp::shutdown();return 0;
}
