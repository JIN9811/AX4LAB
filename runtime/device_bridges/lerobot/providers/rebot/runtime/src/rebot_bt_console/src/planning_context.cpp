#include "rebot_bt_console/motion.hpp"
#include <moveit/task_constructor/solvers/pipeline_planner.h>
#include <algorithm>
#include <set>
#include <thread>
#include <tinyxml2.h>

namespace rebot_bt {
namespace {
using namespace std::chrono_literals;
std::string with_mtc_end_effectors(const std::string& urdf, const std::string& srdf) {
  tinyxml2::XMLDocument model, semantic;
  if(model.Parse(urdf.c_str())!=tinyxml2::XML_SUCCESS || semantic.Parse(srdf.c_str())!=tinyxml2::XML_SUCCESS)
    return srdf;  // The robot model loader reports malformed descriptions.
  auto* root=semantic.FirstChildElement("robot");
  const auto* robot=model.FirstChildElement("robot");
  if(!root || !robot)return srdf;
  std::set<std::string> links,groups,eefs;
  auto names=[](const auto* root,const char* tag,auto& result) {
    for(const auto* element=root->FirstChildElement(tag);element;element=element->NextSiblingElement(tag))
      if(const auto* name=element->Attribute("name"))result.insert(name);
  };
  names(robot,"link",links);names(root,"group",groups);names(root,"end_effector",eefs);
  bool changed=false;
  for(const std::string side:{"left","right"}) {
    const auto arm=side+"_arm",gripper=side+"_gripper",parent=side+"_gripper_end";
    if(!groups.count(arm)||!groups.count(gripper)||!links.count(parent)||eefs.count(gripper))continue;
    auto* eef=semantic.NewElement("end_effector");
    eef->SetAttribute("name",gripper.c_str());eef->SetAttribute("group",gripper.c_str());
    eef->SetAttribute("parent_link",parent.c_str());eef->SetAttribute("parent_group",arm.c_str());
    root->InsertEndChild(eef);changed=true;
  }
  if(!changed)return srdf;
  tinyxml2::XMLPrinter printer;semantic.Print(&printer);return printer.CStr();
}
bool present(const rclcpp::Parameter& p) {
  const auto v=p.to_parameter_msg().value;
  switch(v.type) {
    case 0:return false;
    case 5:return !v.byte_array_value.empty();
    case 6:return !v.bool_array_value.empty();
    case 7:return !v.integer_array_value.empty();
    case 8:return !v.double_array_value.empty();
    case 9:return !v.string_array_value.empty();
    default:return true;
  }
}
template<class Client,class Future>
auto await_config(Client& client,Future& future,const std::atomic_bool& stop,
                  const std::chrono::steady_clock::time_point deadline) {
  while(future.wait_for(20ms)!=std::future_status::ready) {
    if(stop || std::chrono::steady_clock::now()>=deadline) {
      client->remove_pending_request(future);
      throw std::runtime_error(stop?"MoveIt configuration synchronization canceled":"Current MoveIt configuration timed out; no motion dispatched");
    }
  }
  return future.get();
}
}

PlanningContext::~PlanningContext() {
  feedback_stop=true;
  if(feedback_executor)feedback_executor->cancel();
  if(feedback_thread.joinable())feedback_thread.join();
}

bool planner_parameter_name(const std::string& name) {
  // Keep aligned with console/runtime/planning_parameters.py. Do not import
  // task-server, warehouse, hardware, or dynamic plugin configuration.
  for(const std::string prefix:{"robot_description","ompl.","planning_recovery_"})
    if(name.rfind(prefix,0)==0)return true;
  static const std::set<std::string> exact={"planning_pipelines","default_planning_pipeline",
    "planning_physical_execution","planning_home_contact_tolerance_m",
    "planning_transit_clearance_m","planning_clearance_transition_rad","planning_clearance_transition_m"};
  return exact.count(name);
}

std::shared_ptr<PlanningContext> make_planning_context(
    const rclcpp::Node::SharedPtr& owner,const std::vector<rclcpp::Parameter>& parameters) {
  std::string urdf,srdf;
  for(const auto& p:parameters) {
    if(p.get_name()=="robot_description")urdf=p.as_string();
    if(p.get_name()=="robot_description_semantic")srdf=p.as_string();
  }
  if(urdf.empty()||srdf.empty())throw std::runtime_error("Current MoveIt robot model is incomplete; no motion dispatched");
  auto result=std::make_shared<PlanningContext>();result->parameters=parameters;
  // Older live Rebot sessions lack eef declarations. Supply metadata to this
  // planning model only; preserve source parameters/fingerprint and all joints,
  // geometry, named poses and collision policy on every configuration refresh.
  auto model_parameters=parameters;
  for(auto& parameter:model_parameters)
    if(parameter.get_name()=="robot_description_semantic")
      parameter=rclcpp::Parameter("robot_description_semantic",with_mtc_end_effectors(urdf,srdf));
  // A solver can run several times per task. Only the task's explicit Plan
  // operation should publish the assembled preview, never individual solves.
  for (auto& parameter : model_parameters) {
    if (parameter.get_name() != "ompl.response_adapters" ||
        parameter.get_type() != rclcpp::ParameterType::PARAMETER_STRING_ARRAY) continue;
    auto adapters = parameter.as_string_array();
    adapters.erase(std::remove(adapters.begin(), adapters.end(),
        "default_planning_response_adapters/DisplayMotionPath"), adapters.end());
    parameter = rclcpp::Parameter("ompl.response_adapters", adapters);
  }
  static std::atomic_uint64_t generation{0};
  auto options=rclcpp::NodeOptions().context(owner->get_node_base_interface()->get_context())
    .use_global_arguments(false).automatically_declare_parameters_from_overrides(true)
    .parameter_overrides(model_parameters).start_parameter_services(false).start_parameter_event_publisher(false);
  result->node=std::make_shared<rclcpp::Node>("bt_console_planner_"+std::to_string(++generation),owner->get_namespace(),options);
  result->model_loader=std::make_shared<robot_model_loader::RobotModelLoader>(result->node,"robot_description");
  result->model=result->model_loader->getModel();
  if(!result->model)throw std::runtime_error("Current MoveIt robot model could not be loaded");
  result->scenes=std::make_unique<PlanningSceneFactory>(result->model);
  result->fingerprint=model_fingerprint(urdf,srdf);
  const auto& groups=result->model->getJointModelGroupNames();
  if(std::find(groups.begin(),groups.end(),"left_arm")!=groups.end() || std::find(groups.begin(),groups.end(),"right_arm")!=groups.end()) {
    result->pipeline=std::make_shared<moveit::task_constructor::solvers::PipelinePlanner>(result->node,"ompl","RRTConnect");
    result->pipeline->init(result->model);
  }
  // Physical response adapters receive measured/retained targets on this node.
  // Keep those callbacks running while the task thread plans synchronously.
  rclcpp::ExecutorOptions executor_options;
  executor_options.context=owner->get_node_base_interface()->get_context();
  result->feedback_executor=std::make_unique<rclcpp::executors::SingleThreadedExecutor>(executor_options);
  result->feedback_executor->add_node(result->node);
  result->feedback_thread=std::thread([context=result.get()] {
    try {
      // A bounded spin also handles destruction immediately after construction:
      // cancel() may precede the first spin, but joining must still terminate.
      while(!context->feedback_stop && rclcpp::ok(context->node->get_node_base_interface()->get_context()))
        context->feedback_executor->spin_once(50ms);
    } catch(const std::exception& e) {
      RCLCPP_ERROR(context->node->get_logger(),"Planning feedback executor stopped: %s",e.what());
    }
  });
  return result;
}

std::shared_ptr<PlanningContext> MotionContext::current_planning_context() const {
  std::lock_guard<std::mutex> lock(planning_mutex_);return planning_context_;
}

std::shared_ptr<PlanningContext> MotionContext::sync_planning_context(const std::atomic_bool& stop) {
  using namespace std::chrono_literals;
  const auto deadline=std::chrono::steady_clock::now()+5s;
  while(!config_list_->service_is_ready() || !config_get_->service_is_ready()) {
    if(stop || std::chrono::steady_clock::now()>=deadline)
      throw std::runtime_error("Current MoveIt configuration unavailable; no motion dispatched");
    std::this_thread::sleep_for(20ms);
  }
  auto request=std::make_shared<rcl_interfaces::srv::ListParameters::Request>();
  auto listing=config_list_->async_send_request(request);
  auto names=await_config(config_list_,listing,stop,deadline)->result.names;
  names.erase(std::remove_if(names.begin(),names.end(),[](const auto& n){return !planner_parameter_name(n);}),names.end());
  std::sort(names.begin(),names.end());
  std::vector<rclcpp::Parameter> parameters;
  std::function<void(size_t,size_t)> read=[&](size_t begin,size_t end) {
    if(begin==end)return;
    auto req=std::make_shared<rcl_interfaces::srv::GetParameters::Request>();
    req->names.assign(names.begin()+begin,names.begin()+end);
    auto pending=config_get_->async_send_request(req);
    const auto response=await_config(config_get_,pending,stop,deadline);
    if(response->values.empty()) {
      // A declared but uninitialized parameter makes rclcpp reject its entire
      // batch. Match the existing startup importer by isolating unset entries.
      if(end-begin>1){const auto middle=begin+(end-begin)/2;read(begin,middle);read(middle,end);}
      return;
    }
    if(response->values.size()!=req->names.size())throw std::runtime_error("Invalid MoveIt parameter response");
    for(size_t i=0;i<response->values.size();++i) {
      rcl_interfaces::msg::Parameter message;message.name=req->names[i];message.value=response->values[i];
      auto p=rclcpp::Parameter::from_parameter_msg(message);if(present(p))parameters.push_back(std::move(p));
    }
  };
  read(0,names.size());
  if(stop)throw std::runtime_error("MoveIt configuration synchronization canceled");
  auto previous=current_planning_context();
  if(previous && previous->parameters.size()==parameters.size() &&
     std::equal(parameters.begin(),parameters.end(),previous->parameters.begin(),
       [](const auto& a,const auto& b){return a.to_parameter_msg()==b.to_parameter_msg();}))return previous;
  auto refreshed=make_planning_context(node_,parameters);
  {std::lock_guard<std::mutex> lock(planning_mutex_);planning_context_=refreshed;}
  {std::lock_guard<std::mutex> lock(trajectory_mutex_);trajectory_cache_.clear();}
  RCLCPP_INFO(node_->get_logger(),"MTC planning context synchronized with current MoveIt configuration");
  return refreshed;
}
}  // namespace rebot_bt
