#include "rebot_bt_console/motion.hpp"
#include "rebot_bt_console/preplan_scene.hpp"
#include "rebot_bt_console/tray_release.hpp"
#include "rebot_bt_console/owner_health.hpp"
#include "rebot_bt_console/native_guard.hpp"
#include "rebot_bt_console/gripper_planner.hpp"
#include "rebot_bt_console/grasp_candidate.hpp"
#include "rebot_bt_console/arm_path.hpp"
#include <moveit/task_constructor/solvers/cartesian_path.h>
#include <std_srvs/srv/trigger.hpp>
#include <moveit/task_constructor/introspection.h>
#include <moveit/task_constructor/cost_terms.h>
#include <sstream>
#include <moveit/task_constructor/task.h>
#include <moveit/task_constructor/stages/fixed_state.h>
#include <moveit/task_constructor/stages/move_to.h>
#include <moveit/task_constructor/solvers/pipeline_planner.h>
#include <moveit/task_constructor/solvers/joint_interpolation.h>
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/warehouse/state_storage.hpp>
#include <moveit/robot_state/conversions.hpp>
#include <moveit_task_constructor_msgs/msg/sub_trajectory.hpp>
#include <warehouse_ros/database_loader.h>
#include <nlohmann/json.hpp>
#include <sqlite3.h>
#include <unistd.h>
#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <optional>
#include <thread>
namespace rebot_bt {
namespace mtc=moveit::task_constructor;
using namespace std::chrono_literals;
namespace {
using TransferService=rcl_interfaces::srv::SetParametersAtomically;
constexpr auto transfer_acceptance_timeout=5s;
constexpr auto transfer_heartbeat_timeout=8s;
constexpr auto transfer_stop_timeout=15s;

bool fresh_transfer_timestamp(double timestamp) {
  const auto now=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
  return std::isfinite(timestamp) && now-timestamp>=-.25 && now-timestamp<3.;
}

std::string transfer_job_id(const std::string& reply,const MotionRequest& request) {
  const auto job=Json::parse(reply);
  const auto id=job.at("job_id").get<std::string>();
  require(identifier(id) && job.at("project_id")==request.task_id &&
          job.at("revision").is_number_integer() && job.at("revision")==request.revision,
          "MTC transfer acceptance identity differs from saved task");
  if(!request.run_id.empty())
    require(job.at("run_id")==request.run_id && job.at("node_id")==request.node_id,
            "Printer pick acceptance identity differs from the running node");
  return id;
}

void cancel_transfer_job(const rclcpp::Client<TransferService>::SharedPtr& client,const std::string& id) {
  auto call=std::make_shared<TransferService::Request>();
  call->parameters={rclcpp::Parameter("job_id",id).to_parameter_msg()};
  // The matching worker heartbeat is authoritative, even if the cancel reply is lost.
  client->remove_pending_request(client->async_send_request(call));
}

// The warehouse plugin can initialize collection tables. Give it a disposable
// SQLite snapshot, never the user's database connection.
struct Snapshot {
  std::string path;
  Snapshot(const std::string& source) {
    char temporary[]="/tmp/rebot-bt-states-XXXXXX";
    const int fd=mkstemp(temporary);
    if(fd<0) throw std::runtime_error("Cannot create private state snapshot");
    close(fd);path=temporary;
    sqlite3 *from=nullptr,*to=nullptr;
    try {
      if(sqlite3_open_v2(source.c_str(),&from,SQLITE_OPEN_READONLY,nullptr)!=SQLITE_OK)
        throw std::runtime_error("Stored state database unavailable");
      sqlite3_stmt* schema=nullptr;
      const int schema_result=sqlite3_prepare_v2(from,"SELECT Data,M_robot_id,M_state_id FROM \"T_moveit_robot_states@robot_states\" LIMIT 0",-1,&schema,nullptr);
      if(schema)sqlite3_finalize(schema);
      if(schema_result!=SQLITE_OK)throw std::runtime_error("Stored state database schema unavailable; save a state in the existing planning session first");
      if(sqlite3_open_v2(path.c_str(),&to,SQLITE_OPEN_READWRITE,nullptr)!=SQLITE_OK)
        throw std::runtime_error("State snapshot unavailable");
      auto backup=sqlite3_backup_init(to,"main",from,"main");
      if(!backup) throw std::runtime_error("Cannot snapshot state database");
      const int result=sqlite3_backup_step(backup,-1);
      sqlite3_backup_finish(backup);
      if(result!=SQLITE_DONE) throw std::runtime_error("Stored state database busy; retry after saving");
      sqlite3_close(from);sqlite3_close(to);
    } catch(...) {
      if(from)sqlite3_close(from);if(to)sqlite3_close(to);std::filesystem::remove(path);throw;
    }
  }
  ~Snapshot(){std::error_code ec;std::filesystem::remove(path,ec);}
};
}
MotionContext::MotionContext(rclcpp::Node::SharedPtr node,bool sim):simulation(sim),node_(node) {
  callbacks_=node_->create_callback_group(rclcpp::CallbackGroupType::Reentrant);
  config_list_=node_->create_client<rcl_interfaces::srv::ListParameters>("/move_group/list_parameters",rclcpp::ServicesQoS(),callbacks_);
  config_get_=node_->create_client<rcl_interfaces::srv::GetParameters>("/move_group/get_parameters",rclcpp::ServicesQoS(),callbacks_);
  scene_client_=node_->create_client<moveit_msgs::srv::GetPlanningScene>("/get_planning_scene",rclcpp::ServicesQoS(),callbacks_);
  native_path_pub_=node_->create_publisher<moveit_msgs::msg::DisplayTrajectory>("/display_planned_path",rclcpp::QoS(1).transient_local());
  rclcpp::SubscriptionOptions options;options.callback_group=callbacks_;
  measured_sub_=node_->create_subscription<sensor_msgs::msg::JointState>(
    simulation?"/joint_states":"/hardware/joint_states",rclcpp::SensorDataQoS(),[this](sensor_msgs::msg::JointState::ConstSharedPtr msg){
      std::lock_guard<std::mutex> lock(mutex_);measured_=*msg;measured_received_=std::chrono::steady_clock::now();
    },options);
  if(simulation) return;
  // A console-only software replacement can inherit the retiring runtime's
  // operator-reconciliation latch without changing the motor owner.
  if (const auto* detail = std::getenv("REBOT_TASKS_INHERITED_RECOVERY"); detail && *detail) {
    recovery_detail_ = detail;
    recovery_required_ = true;
  }
  warehouse_=node_->get_parameter("warehouse_host").as_string();
  trajectory_directory_=node_->get_parameter("teaching_trajectory_directory").as_string();
  if(node_->get_parameter("warehouse_plugin").as_string()!="warehouse_ros_sqlite::DatabaseConnection")
    throw std::runtime_error("Only the existing SQLite warehouse is supported");
  std::vector<rclcpp::Parameter> initial_parameters;
  auto names=node_->list_parameters({},0).names;std::sort(names.begin(),names.end());
  for(const auto& name:names)if(planner_parameter_name(name)) {
    const auto value=node_->get_parameter(name);
    if(value.get_type()!=rclcpp::ParameterType::PARAMETER_NOT_SET)initial_parameters.push_back(value);
  }
  planning_context_=make_planning_context(node_,initial_parameters);
  warehouse_loader_=std::make_unique<warehouse_ros::DatabaseLoader>(node_);
  client_=rclcpp_action::create_client<Execute>(node_,"/mtc_native/execute_task_solution",callbacks_);
  replay_client_=node_->create_client<rcl_interfaces::srv::SetParameters>("/planning/prepare_teaching_replay",rclcpp::ServicesQoS(),callbacks_);
  transfer_client_=node_->create_client<TransferService>("/grasp_search/mtc_transfer",rclcpp::ServicesQoS(),callbacks_);
  transfer_cancel_=node_->create_client<TransferService>("/grasp_search/mtc_transfer/cancel",rclcpp::ServicesQoS(),callbacks_);
  output_sub_=node_->create_subscription<std_msgs::msg::String>("/hardware/output_status",10,[this](std_msgs::msg::String::ConstSharedPtr msg){
    bool okay=false,recoverable=false,waiting=false;
    std::string detail="invalid owner status";
    try {
      const auto o=nlohmann::json::parse(msg->data);
      okay=owner_healthy(o);
      detail=owner_health_detail(o);
      recoverable=owner_recoverable(o);
      waiting=!okay && waiting_at_home(o);
    }catch(const std::exception&){}
    std::lock_guard<std::mutex> lock(mutex_);output_healthy_=okay;waiting_home_=waiting;output_health_detail_=detail;output_recoverable_=recoverable;output_received_=std::chrono::steady_clock::now();
  },options);
  targets_sub_=node_->create_subscription<sensor_msgs::msg::JointState>("/hardware/accepted_targets",10,[this](sensor_msgs::msg::JointState::ConstSharedPtr msg){
    std::lock_guard<std::mutex> lock(mutex_);targets_=*msg;targets_received_=std::chrono::steady_clock::now();
  },options);
  transfer_sub_=node_->create_subscription<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local(),
    [this](std_msgs::msg::String::ConstSharedPtr msg){transfer_status(*msg);},options);
}
bool MotionContext::healthy() const {
  return owner_health_error().empty();
}
std::string MotionContext::owner_health_error(bool* waiting_home) const {
  std::lock_guard<std::mutex> lock(mutex_);const auto now=std::chrono::steady_clock::now();
  const auto output_age=std::chrono::duration_cast<std::chrono::milliseconds>(now-output_received_).count();
  const auto targets_age=std::chrono::duration_cast<std::chrono::milliseconds>(now-targets_received_).count();
  if(output_age>=1000)return "owner status stale ("+std::to_string(output_age)+" ms)";
  if(waiting_home)*waiting_home=waiting_home_ && targets_age<1000;
  if(!output_healthy_)return output_health_detail_;
  if(targets_age>=1000)return "accepted targets stale ("+std::to_string(targets_age)+" ms)";
  return {};
}
bool MotionContext::ready() const {
  return readiness_error().empty();
}
void MotionContext::reconcile_recovery() {
  require(!unresolved(),"Native action outcome is unresolved; confirm cancellation before recovery");
  if(!simulation) {
    const auto deadline=std::chrono::steady_clock::now()+1s;
    while(true) {
      {
        std::lock_guard<std::mutex> lock(mutex_);
        require(output_recoverable_ && std::chrono::steady_clock::now()-output_received_<1s,
                "Planning owner is still moving, faulted, held while enabled, or stale");
        require(fresh_measured_locked(),"Fresh measured joint feedback required for recovery");
        if(search_reconciled_ && std::chrono::steady_clock::now()-search_received_<1s)break;
      }
      require(std::chrono::steady_clock::now()<deadline,"Search worker has not completed recovery");
      std::this_thread::sleep_for(20ms);
    }
  }
  {std::lock_guard<std::mutex> lock(trajectory_mutex_);trajectory_cache_.clear();}
  native_mtc_preview_.reset();detected_runs_.clear();
  {std::lock_guard<std::mutex> lock(mutex_);recovery_detail_.clear();}
  recovery_required_=false;
}
std::string MotionContext::complete_specimen_task() {
  const auto started=std::chrono::steady_clock::now();
  // Root physical success: retire the native preview/introspection scene now,
  // rather than holding it (and its meshes) until the next recovery/run.
  native_mtc_preview_.reset();
  const auto preview_disposed=std::chrono::steady_clock::now();
  detected_runs_.clear();
  const auto service_started=std::chrono::steady_clock::now();
  const auto report_timing=[&](const char* outcome) {
    const auto finished=std::chrono::steady_clock::now();
    RCLCPP_INFO(node_->get_logger(),
                "Task completion timing outcome=%s native_preview_dispose_s=%.6f detection_clear_s=%.6f specimen_service_s=%.6f total_s=%.6f",
                outcome,std::chrono::duration<double>(preview_disposed-started).count(),
                std::chrono::duration<double>(service_started-preview_disposed).count(),
                std::chrono::duration<double>(finished-service_started).count(),
                std::chrono::duration<double>(finished-started).count());
  };
  if(simulation || !specimen_work_) {report_timing("no_specimen_work");return {};}
  const std::atomic_bool stop{false};
  try {
    const auto reply=grasp_service("/grasp_search/complete_specimen",10s,stop);
    report_timing("acknowledged");return reply;
  }catch(const std::exception& e) {
    report_timing("pending");
    // Motion has completed. Report cleanup separately rather than turning a
    // completed physical sequence into a failed motion or replaying it.
    const auto message=std::string("Specimen cleanup pending: ")+e.what();
    RCLCPP_WARN(node_->get_logger(),"%s",message.c_str());return message;
  }
}
std::string MotionContext::readiness_error() const {
  if(unresolved())return "UNKNOWN: native action unresolved; operator reconciliation required";
  if(recovery_required())return "RECOVERY_REQUIRED: "+recovery_detail();
  if(simulation)return {};
  if(!healthy())return "Planning owner unavailable: output disabled, held, faulted, or owner feedback stale";
  if(!client_->action_server_is_ready())return "Native MTC execution action unavailable";
  if(!scene_client_->service_is_ready())return "Planning scene service unavailable";
  return {};
}
std::string MotionContext::plan_readiness_error() const {
  if(unresolved() || recovery_required())return "Runtime blocked pending operator reconciliation";
  if(simulation)return {};
  if(!scene_client_->service_is_ready())return "Planning scene service unavailable";
  if(!transfer_client_->service_is_ready() || !transfer_cancel_->service_is_ready())
    return "MTC transfer or cancel service unavailable";
  std::lock_guard<std::mutex> lock(mutex_);
  return fresh_measured_locked()?"":"Fresh measured joint feedback unavailable";
}
bool MotionContext::fresh_measured_locked() const {
  const auto& stamp=measured_.header.stamp;
  if(std::chrono::steady_clock::now()-measured_received_>=750ms || stamp.sec<0 || stamp.nanosec>=1000000000 ||
     measured_.name.empty() || measured_.name.size()!=measured_.position.size() ||
     !std::all_of(measured_.position.begin(),measured_.position.end(),[](double value){return std::isfinite(value);}))
    return false;
  const auto age=(node_->now()-rclcpp::Time(stamp)).seconds();
  return age>=0 && age<.75;
}
planning_scene::PlanningScenePtr MotionContext::request_scene(const PlanningContext& planning,
                                                               const std::atomic_bool& stop,
                                                               std::shared_ptr<moveit_msgs::msg::PlanningScene>* environment) {
  auto request=std::make_shared<moveit_msgs::srv::GetPlanningScene::Request>();
  request->components.components=1023;
  auto pending=scene_client_->async_send_request(request);
  const auto deadline=std::chrono::steady_clock::now()+5s;
  while(pending.wait_for(20ms)!=std::future_status::ready) {
    if(stop || std::chrono::steady_clock::now()>deadline) {
      scene_client_->remove_pending_request(pending);
      if(stop)return {};
      throw std::runtime_error("Planning scene request timed out");
    }
  }
  if(stop)return {};
  auto response=pending.get();
  auto scene=planning.scenes->create(response->scene);
  if(environment) {
    normalize_preplan_scene(response->scene, planning.model->getModelFrame());
    *environment=std::make_shared<moveit_msgs::msg::PlanningScene>(std::move(response->scene));
  }
  return scene;
}
std::string MotionContext::recovery_detail() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return recovery_detail_;
}
void MotionContext::mark_unresolved(const std::string& reason) {
  unresolved_=true;RCLCPP_ERROR(node_->get_logger(),"Unresolved native action; new tasks blocked: %s",reason.c_str());
}
std::vector<std::string> MotionContext::states() {
  if(simulation) return {};
  std::lock_guard<std::mutex> lock(warehouse_mutex_);
  const auto planning=current_planning_context();
  Snapshot snapshot(warehouse_);auto db=warehouse_loader_->loadDatabase();
  db->setParams(snapshot.path,0);if(!db->connect())throw std::runtime_error("Cannot open state snapshot");
  moveit_warehouse::RobotStateStorage storage(db);std::vector<std::string> names;
  storage.getKnownRobotStates(names,planning->model->getName());return names;
}
Json MotionContext::trajectories() {
  std::lock_guard<std::mutex> lock(trajectory_mutex_);
  Json entries=Json::array();size_t rejected=0;std::set<std::string> seen;
  if(simulation)return {{"trajectories",entries},{"message","Workflow simulation; no physical recordings"}};
  const auto planning=current_planning_context();
  if(!std::filesystem::exists(trajectory_directory_))return {{"trajectories",entries},{"message","No recordings"}};
  for(const auto& entry:std::filesystem::directory_iterator(trajectory_directory_)) {
    if(entry.path().extension()!=".json")continue;
    const auto id=entry.path().stem().string();seen.insert(id);struct stat info{};
    if(lstat(entry.path().c_str(),&info)!=0||!S_ISREG(info.st_mode)){++rejected;trajectory_cache_.erase(id);continue;}
    const auto signature=std::to_string(info.st_dev)+":"+std::to_string(info.st_ino)+":"+std::to_string(info.st_size)+":"+std::to_string(info.st_mtim.tv_sec)+":"+std::to_string(info.st_mtim.tv_nsec);
    auto cache=trajectory_cache_.find(id);if(cache!=trajectory_cache_.end()&&cache->second.first==signature){if(cache->second.second.is_null())++rejected;else entries.push_back(cache->second.second);continue;}
    try {
      const auto t=read_trajectory(trajectory_directory_,entry.path().stem().string(),planning->model->getName(),planning->fingerprint);
      for(const auto& p:t.points)for(size_t j=0;j<t.joints.size();j++) {
        require(planning->model->getJointOfVariable(t.joints[j])!=nullptr,"Unknown recorded joint");
        require(t.joint_units[j]==(planning->model->getJointOfVariable(t.joints[j])->getType()==moveit::core::JointModel::PRISMATIC?"m":"rad"),"Recorded joint unit differs from model");
        const auto& bounds=planning->model->getVariableBounds(t.joints[j]);
        require(!bounds.position_bounded_||(p.positions[j]>=bounds.min_position_&&p.positions[j]<=bounds.max_position_),"Recorded joint outside model bounds");
      }
      Json metadata={{"id",t.id},{"name",t.name},{"arm",t.arm},{"duration_s",t.points.back().time},{"samples",t.points.size()}};
      trajectory_cache_[id]={signature,metadata};entries.push_back(std::move(metadata));
    }catch(const std::exception&){++rejected;trajectory_cache_[id]={signature,nullptr};}
  }
  for(auto it=trajectory_cache_.begin();it!=trajectory_cache_.end();)if(!seen.count(it->first))it=trajectory_cache_.erase(it);else ++it;
  std::sort(entries.begin(),entries.end(),[](const Json& a,const Json& b){return a.at("name").get<std::string>()<b.at("name").get<std::string>();});
  return {{"trajectories",entries},{"message",rejected?std::to_string(rejected)+" invalid or incompatible recordings excluded":""}};
}
std::map<std::string,MotionContext::JointValues> MotionContext::read_states(
    const std::vector<std::string>& names,const std::string& robot) {
  std::lock_guard<std::mutex> lock(warehouse_mutex_);
  Snapshot snapshot(warehouse_);auto db=warehouse_loader_->loadDatabase();
  db->setParams(snapshot.path,0);if(!db->connect())throw std::runtime_error("Cannot open state snapshot");
  moveit_warehouse::RobotStateStorage storage(db);
  std::map<std::string,JointValues> states;
  for(const auto& name:names) {
    if(states.count(name))continue;
    moveit_warehouse::RobotStateWithMetadata saved;
    require(storage.getRobotState(saved,name,robot),"Stored state not found for this robot: "+name);
    const auto& joints=saved->joint_state;
    require(joints.name.size()==joints.position.size(),"Malformed stored state");
    auto& values=states[name];
    for(size_t i=0;i<joints.name.size();++i)
      require(values.emplace(joints.name[i],joints.position[i]).second,"Duplicate stored joint");
  }
  return states;
}
std::string MotionContext::grasp_service(const std::string& name,std::chrono::seconds timeout,
                                         const std::atomic_bool& stop) {
  using Trigger=std_srvs::srv::Trigger;
  auto client=node_->create_client<Trigger>(name,rclcpp::ServicesQoS(),callbacks_);
  const auto discovery=std::chrono::steady_clock::now()+2s;
  while(!client->service_is_ready()) {
    if(stop)throw std::runtime_error("Grasp service wait canceled");
    if(std::chrono::steady_clock::now()>=discovery)throw std::runtime_error(name+" unavailable");
    client->wait_for_service(20ms);
  }
  if(stop)throw std::runtime_error("Grasp service wait canceled");
  auto pending=client->async_send_request(std::make_shared<Trigger::Request>());
  const auto deadline=std::chrono::steady_clock::now()+timeout;
  while(pending.wait_for(20ms)!=std::future_status::ready) {
    if(stop || std::chrono::steady_clock::now()>=deadline) {
      client->remove_pending_request(pending);
      throw std::runtime_error(name+(stop?" wait canceled; request may still finish":" response timed out"));
    }
  }
  const auto response=pending.get();
  require(response->success,name+" failed: "+response->message);
  return response->message;
}
void MotionContext::transfer_status(const std_msgs::msg::String& message) {
  try {
    const auto report=Json::parse(message.data);
    const auto timestamp=report.at("timestamp").get<double>();
    if(!fresh_transfer_timestamp(timestamp))return;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      search_reconciled_=report.at("busy").is_boolean() && !report.at("busy").get<bool>() &&
        report.at("recovery_required").is_boolean() && !report.at("recovery_required").get<bool>();
      search_received_=std::chrono::steady_clock::now();
    }
    const auto& job=report.at("mtc_transfer");
    if(!job.contains("job_id") || !job.at("revision").is_number_integer())return;
    const auto node=job.find("node_id");
    TransferStatus status{
      job.at("job_id").get<std::string>(),job.at("project_id").get<std::string>(),
      node!=job.end() && node->is_string()?node->get<std::string>():std::string{},
      job.value("run_id",std::string{}),
      job.at("phase").get<std::string>(),job.at("detail").get<std::string>(),
      job.at("revision").get<int64_t>(),job.at("busy").get<bool>(),report.value("recovery_required",false),
      timestamp,std::chrono::steady_clock::now(),{}};
    // Older workers have no proof. Never infer a return from plain FAILED,
    // a prior home_completion, the GUI arm or a diagnostic message.
    if(!status.busy && !status.recovery && status.phase=="FAILED" &&
       report.contains("busy") && report.at("busy")==false &&
       report.contains("cloud_attached") && report.at("cloud_attached")==false &&
       report.contains("recovery_required") && report.at("recovery_required")==false &&
       job.contains("held") && job.at("held")==false && job.contains("empty_home") &&
       job.contains("assigned_side") && job.at("assigned_side").is_string()) {
      const auto& proof=job.at("empty_home");
      if(proof.contains("job_id") && proof.at("job_id")==status.job_id &&
         proof.contains("side") && proof.at("side")==job.at("assigned_side"))
        status.empty_home_arm=proof.at("side").get<std::string>();
    }
    if(!identifier(status.job_id) || !identifier(status.task_id) || status.revision<=0)return;
    std::lock_guard<std::mutex> lock(mutex_);
    auto old=std::find_if(transfer_statuses_.begin(),transfer_statuses_.end(),[&](const auto& item) {
      return item.job_id==status.job_id && item.task_id==status.task_id && item.revision==status.revision &&
             item.node_id==status.node_id && item.run_id==status.run_id;
    });
    if(old!=transfer_statuses_.end()) {
      if(old->timestamp>=timestamp)return;
      transfer_statuses_.erase(old);
    }
    transfer_statuses_.push_back(std::move(status));
    if(transfer_statuses_.size()>16)transfer_statuses_.pop_front();
  } catch(const std::exception&) {
    // Only a complete fresh heartbeat can settle the worker's state.
  }
}

std::string MotionContext::transfer(const MotionRequest& request,const std::atomic_bool& stop,
                                    std::string& accepted_job) {
  require(identifier(request.task_id) && request.revision>0,"MTC transfer requires saved task provenance");
  JointValues endpoint;
  bool primed=false;
  const bool held_pick=request.destination=="held_home";
  if(held_pick)
    require(held_pick_source(request.source) && identifier(request.node_id)
            && ((printer_support(request.source) && identifier(request.run_id)) || !request.mtc_spec.empty()),
            "Held pickup requires a registered support and saved node provenance");
  const bool plan_only=request.operation=="plan";
  if(plan_only) {
    const auto error=plan_readiness_error();
    require(error.empty(),error);
  } else {
    require(ready(),"Planning session is not ready for MTC transfer");
  }
  const auto discovery=std::chrono::steady_clock::now()+2s;
  while(!transfer_client_->service_is_ready() || !transfer_cancel_->service_is_ready()) {
    if(stop)return {};
    if(std::chrono::steady_clock::now()>=discovery)throw std::runtime_error("MTC transfer or cancel service unavailable");
    std::this_thread::sleep_for(20ms);
  }
  auto call=std::make_shared<TransferService::Request>();
  call->parameters={
    rclcpp::Parameter("project_id",request.task_id).to_parameter_msg(),
    rclcpp::Parameter("revision",request.revision).to_parameter_msg(),
    rclcpp::Parameter("side",request.transfer_arm).to_parameter_msg(),
    rclcpp::Parameter("source",request.source).to_parameter_msg(),
    rclcpp::Parameter("destination",request.destination).to_parameter_msg(),
    rclcpp::Parameter("operation",request.operation).to_parameter_msg()};
  if(held_pick || !request.mtc_spec.empty()) {
    call->parameters.push_back(rclcpp::Parameter("mtc_spec",request.mtc_spec).to_parameter_msg());
    call->parameters.push_back(rclcpp::Parameter("node_id",request.node_id).to_parameter_msg());
  }
  if(held_pick) {
    if(!request.state.empty()) {
      const auto planning=current_planning_context();
      const auto* arm=planning->model->getJointModelGroup(request.transfer_arm+"_arm");
      require(arm && request.source=="utm_platen","A taught endpoint requires a selected UTM pickup arm");
      const auto stored=read_states({request.state},planning->model->getName()).at(request.state);
      Json goal=Json::object();
      for(const auto& name:arm->getVariableNames()) {
        const auto& bounds=planning->model->getVariableBounds(name);
        require(stored.count(name) && std::isfinite(stored.at(name)) &&
                (!bounds.position_bounded_ || (stored.at(name)>=bounds.min_position_ && stored.at(name)<=bounds.max_position_)),
                "Missing or invalid taught joint: "+name);
        goal[name]=stored.at(name);
        endpoint.emplace(name,stored.at(name));
      }
      call->parameters.push_back(rclcpp::Parameter("held_goal",goal.dump()).to_parameter_msg());
    }
    if(!request.run_id.empty()) call->parameters.push_back(rclcpp::Parameter("run_id",request.run_id).to_parameter_msg());
    call->parameters.push_back(rclcpp::Parameter("vision_backend",request.vision_backend).to_parameter_msg());
  }
  if(stop)return {};
  if(plan_only) {
    const auto error=plan_readiness_error();
    require(error.empty(),error);
  } else {
    require(healthy(),"Planning owner became unhealthy before MTC transfer");
  }
  const auto dispatched=std::chrono::steady_clock::now();
  const auto unknown=[this](const std::string& reason) {
    mark_unresolved(reason);
    return std::runtime_error("UNKNOWN: "+reason+"; replacement blocked");
  };
  auto pending=[&] {
    try {return transfer_client_->async_send_request(call);}
    catch(const std::exception&) {throw unknown("MTC transfer dispatch outcome unavailable");}
  }();
  if(pending.wait_for(transfer_acceptance_timeout)!=std::future_status::ready) {
    // A stop or timeout during dispatch cannot be treated as rejection. Cancel
    // a delayed acceptance by its job id and retain the unresolved latch.
    auto error=unknown("MTC transfer acceptance timed out");
    std::thread([request,client=transfer_client_,cancel=transfer_cancel_,pending=std::move(pending)]() mutable {
      try {
        if(pending.wait_for(1min)!=std::future_status::ready) {
          client->remove_pending_request(pending);
          return;
        }
        const auto response=pending.get();
        if(response && response->result.successful)
          cancel_transfer_job(cancel,transfer_job_id(response->result.reason,request));
      } catch(const std::exception&) {}
    }).detach();
    throw error;
  }
  TransferService::Response::SharedPtr acceptance;
  try {acceptance=pending.get();}
  catch(const std::exception&) {throw unknown("MTC transfer acceptance outcome unavailable");}
  if(!acceptance)throw unknown("MTC transfer returned no acceptance");
  check_pickup_acceptance(acceptance->result.successful,held_pick && !plan_only,acceptance->result.reason);
  std::string id;
  try {id=transfer_job_id(acceptance->result.reason,request);}
  catch(const std::exception&) {throw unknown("MTC transfer acceptance identity unavailable");}

  accepted_job=id;
  const auto execution_deadline=dispatched+(request.operation=="run"?60min:10min);
  auto last_heartbeat=std::chrono::steady_clock::now();
  std::optional<std::chrono::steady_clock::time_point> cancel_deadline;
  std::optional<std::chrono::steady_clock::time_point> feedback_deadline;
  std::string interruption;
  while(rclcpp::ok()) {
    std::optional<TransferStatus> job;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      const auto match=std::find_if(transfer_statuses_.rbegin(),transfer_statuses_.rend(),[&](const auto& item) {
        return item.job_id==id && item.task_id==request.task_id && item.revision==request.revision &&
               (request.node_id.empty() || item.node_id==request.node_id) &&
               (request.run_id.empty() || item.run_id==request.run_id) &&
               item.received>=dispatched && fresh_transfer_timestamp(item.timestamp);
      });
      if(match!=transfer_statuses_.rend())job=*match;
    }
    if(job) {
      last_heartbeat=std::max(last_heartbeat,job->received);
      const auto& phase=job->phase;
      if(!primed && !stop && !plan_only && !endpoint.empty() && job->busy && !job->recovery &&
          !cancel_deadline && phase=="LIFT") {
        // The real attachment is now present. Plan from the exact taught
        // endpoint while the grasp worker carries it. No dispatch here.
        primed=true;
        prime_successor(request,endpoint);
      }
      if(!job->busy && (phase=="PLANNED" || phase=="DONE" || phase=="CANCELED" ||
                        phase=="FAILED" || phase=="RECOVERY_REQUIRED")) {
        if(job->recovery || phase=="RECOVERY_REQUIRED") {
          auto detail=job->detail.empty()?"Reconcile the interrupted MTC transfer":job->detail;
          // The worker reports the stop's consequence; retain the first cause
          // from this coordinator in the GUI, run record and recovery latch.
          if(!interruption.empty())detail=interruption+"; "+detail;
          {
            std::lock_guard<std::mutex> lock(mutex_);
            recovery_detail_=detail;
          }
          recovery_required_=true;
          throw std::runtime_error("RECOVERY_REQUIRED: "+detail);
        }
        if(stop && interruption=="MTC transfer canceled by stop request")return {};
        if(!interruption.empty())throw std::runtime_error(interruption+" ("+phase+"): "+job->detail);
        if(stop)return {};
        const auto expected=request.operation=="run"?"DONE":"PLANNED";
        if(phase!=expected && !plan_only && held_pick) {
          const auto outcome=failed_pickup(id,request.transfer_arm,job->empty_home_arm,phase=="FAILED");
          throw MotionFailure(outcome.phase,"MTC transfer "+phase+": "+job->detail,id);
        }
        if(phase!=expected)throw std::runtime_error("MTC transfer "+phase+": "+job->detail);
        if(!plan_only && !endpoint.empty()) pending_tray_arm_ = tray_destination(request);
        return job->detail.empty()?"MTC transfer "+phase:job->detail;
      }
    }

    const auto now=std::chrono::steady_clock::now();
    if(!cancel_deadline) {
      bool waiting_home=false;
      const auto health=request.operation=="run"?owner_health_error(&waiting_home):std::string{};
      // Never affect readiness or dispatch. Only defer cancellation of an
      // unexecuted solve while the stationary owner's new sample arrives.
      if(waiting_home && job && job->phase=="PLANNING" && !stop) {
        if(!feedback_deadline)feedback_deadline=now+400ms;
      } else {
        feedback_deadline.reset();
      }
      if(!health.empty() && (!feedback_deadline || now>=*feedback_deadline))
        interruption="MTC transfer interrupted by planning owner health: "+health;
      else if(now>=execution_deadline)interruption="MTC transfer timed out";
      else if(now-last_heartbeat>=transfer_heartbeat_timeout)interruption="MTC transfer worker status became unavailable";
      if(stop || !interruption.empty()) {
        if(interruption.empty())interruption="MTC transfer canceled by stop request";
        RCLCPP_WARN(node_->get_logger(),
          "Cancel MTC transfer job=%s run=%s phase=%s heartbeat_age_ms=%ld: %s",
          id.c_str(),request.run_id.c_str(),job?job->phase.c_str():"unavailable",
          std::chrono::duration_cast<std::chrono::milliseconds>(now-last_heartbeat).count(),interruption.c_str());
        try {cancel_transfer_job(transfer_cancel_,id);}
        catch(const std::exception& e) {RCLCPP_ERROR(node_->get_logger(),"MTC transfer cancel request: %s",e.what());}
        cancel_deadline=now+transfer_stop_timeout;
      }
    } else if(now>=*cancel_deadline) {
      throw unknown("MTC transfer terminal status unconfirmed after cancellation");
    }
    std::this_thread::sleep_for(20ms);
  }
  throw unknown("ROS stopped while an accepted MTC transfer was active");
}

void MotionContext::check_view_support(const MotionRequest& request,const std::atomic_bool& stop) {
  if(simulation || request.operation!="run" || stop)return;
  require_pickup_view(pickup_views_,request.node_id,[&] {
    const auto reply=grasp_service("/grasp_search/surfaces/list",2s,stop);
    return Json::parse(reply).at("available").get<std::vector<std::string>>();
  });
}

std::string MotionContext::execute(const MotionRequest& request,const std::atomic_bool& stop) {
  std::string tray_arm;
  tray_arm.swap(pending_tray_arm_);  // only the immediate successor can consume the handoff
  if(unresolved() || recovery_required())throw std::runtime_error("Runtime blocked pending operator reconciliation");
  if((((request.kind==MotionKind::MtcTransfer && request.destination!="MoveUntilContact" &&
        request.destination!="ForceControlledMove") || request.kind==MotionKind::MtcTask) && request.operation=="run") ||
     (request.kind==MotionKind::GraspCandidate && request.execute_candidate))specimen_work_=true;
  join_prime(&request);
  if(stop)return {};
  if(request.kind==MotionKind::MtcTask) {
    check_view_support(request,stop);
    if(stop)return {};
    if(tray_arm.empty())return plan_native_task(request,stop);
    auto successor=request;
    successor.tray_arm=std::move(tray_arm);
    return plan_native_task(successor,stop);
  }
  if(request.kind==MotionKind::MtcTransfer) {
    if(simulation)throw std::runtime_error("MTC transfer requires the planning runtime and grasp search services");
    std::string accepted;
    try {return transfer(request,stop,accepted);}
    catch(const MotionFailure&) {throw;}
    catch(const std::exception& e) {
      if(stop || unresolved() || recovery_required() || request.operation!="run")throw;
      if(request.destination!="held_home") {
        if(accepted.empty())throw;
        throw MotionFailure(MotionPhase::MotionInterrupted,e.what(),accepted);
      }
      throw MotionFailure(accepted.empty()?MotionPhase::PickupNotAccepted:MotionPhase::ReturnUnverified,
                          e.what(),accepted);
    }
  }
  const bool merge=request.kind==MotionKind::Merge;
  if(merge && simulation)throw std::runtime_error("MTC Merger requires a planning scene and stored poses");
  const bool gripper=request.kind==MotionKind::Gripper;
  const bool candidate_motion=request.kind==MotionKind::GraspCandidate;
  const bool detect=request.kind==MotionKind::GraspDetect;
  const bool model_operation=request.kind==MotionKind::GraspModel;
  if(simulation && (candidate_motion || detect || model_operation))
    throw std::runtime_error("Grasp tasks require the planning runtime and grasp search services");
  if(stop)return {};
  if(model_operation) {
    require(request.operation=="load" || request.operation=="unload","Invalid grasp model operation");
    return grasp_service("/grasp_search/models/"+request.operation,245s,stop);
  }
  std::string arm,candidate_service;
  std::vector<GraspCandidate> choices;
  if(candidate_motion || detect) {
    arm=grasp_arm(request.group);
    candidate_service="/grasp_search/"+arm+"/mtc_candidate";
    if(detect) {
      // A failed re-detection must not leave an older capture usable by a Fallback.
      detected_runs_[arm]="";
      const auto reply=grasp_service("/grasp_search/"+arm+"/mtc_detect",245s,stop);
      const auto observation=parse_grasp_candidates(reply,arm).front();
      detected_runs_[arm]=observation.run;
      return "Detected "+arm+" candidate "+observation.description();
    }
    choices=parse_grasp_candidates(grasp_service(candidate_service,5s,stop),arm);
    const auto expected=detected_runs_.find(arm);
    require(expected==detected_runs_.end() || expected->second==choices.front().run,
            "Grasp selection differs from this tree's detection; detect again");
  }
  require(request.gripper_mode=="preserve"||request.gripper_mode=="saved","Invalid MoveTo gripper mode");
  if(simulation && request.require_specimen)
    throw std::runtime_error("Specimen attachment requires a planning scene; workflow simulation has none");
  if(simulation) {for(int i=0;i<5 && !stop;i++)std::this_thread::sleep_for(10ms);return {};}
  if(stop) return {};
  if(!ready())throw std::runtime_error("Planning session is not ready (owner health, targets, scene or MTC action)");
  const auto planning=sync_planning_context(stop);
  if(stop)return {};
  auto gripper_range=[&](const std::string& side) {
    const auto* group=planning->model->getJointModelGroup(side+"_gripper");
    std::map<std::string,double> closed,opened;
    require(group&&group->getVariableDefaultPositions("closed",closed)&&group->getVariableDefaultPositions("open",opened),"Calibrated gripper named states unavailable");
    const auto name=side+"_gripper_joint1";
    return std::pair<double,double>{closed.at(name),opened.at(name)};
  };
  auto validate_gripper=[&](const std::string& side,double first,double second) {
    const auto range=gripper_range(side);validate_physical_gripper(first,second,range.first,range.second);
  };
  const bool replay=!request.trajectory.empty();
  RecordedTrajectory recording;
  if(replay) {
    require(std::isfinite(request.speed)&&request.speed>=.1&&request.speed<=1.,"Invalid replay speed");
    recording=read_trajectory(trajectory_directory_,request.trajectory,planning->model->getName(),planning->fingerprint);
    const auto* control=planning->model->getJointModelGroup(recording.arm+"_teaching");
    require(control!=nullptr,"Native teaching control group unavailable; planning model update required");
    require(std::set<std::string>(control->getVariableNames().begin(),control->getVariableNames().end())==std::set<std::string>(recording.joints.begin(),recording.joints.end()),"Native teaching control group differs from recorded joints");
    for(size_t j=0;j<recording.joints.size();j++)require(recording.joint_units[j]==(planning->model->getJointOfVariable(recording.joints[j])->getType()==moveit::core::JointModel::PRISMATIC?"m":"rad"),"Recorded joint unit differs from model");
    require(replay_client_->service_is_ready(),"Timed teaching execution coordinator unavailable");
  }
  const std::string group_name=replay?(recording.arm=="both"?"both_arms":recording.arm+"_arm"):request.group;
  const std::string state_name=merge?"Merged arm poses":candidate_motion?"Grasp "+arm+" "+choices.front().run:replay?recording.name:request.state;
  auto task=std::make_unique<mtc::Task>();task->stages()->setName("Rebot Tasks: "+state_name);task->setRobotModel(planning->model);
  const auto* group=planning->model->getJointModelGroup(group_name);
  if(!group)throw std::runtime_error("Unknown configured planning group");
  std::map<std::string,double> target,all;
  std::vector<std::pair<std::string,std::map<std::string,double>>> grippers;
  if(gripper) {
    if(!group->getVariableDefaultPositions(request.state,target))throw std::runtime_error("SRDF gripper state unavailable: "+request.state);
  } else if(!candidate_motion) {
    if(replay)for(size_t j=0;j<recording.joints.size();j++)all[recording.joints[j]]=recording.points.front().positions[j];
    else if(merge) {
      const auto states=read_states({request.left_state,request.right_state},planning->model->getName());
      for(const auto& side:{std::string("left"),std::string("right")}) {
        const auto* arm_group=planning->model->getJointModelGroup(side+"_arm");
        require(arm_group!=nullptr,"Missing arm group for MTC Merger");
        const auto& pose=states.at(side=="left"?request.left_state:request.right_state);
        for(const auto& joint:arm_group->getVariableNames()) {
          require(pose.count(joint),"Stored "+side+" state missing joint "+joint);
          require(all.emplace(joint,pose.at(joint)).second,"MTC Merger requires disjoint arm joints");
        }
      }
      require(all.size()==group->getVariableNames().size(),"Arm groups differ from combined planning group");
    } else all=read_states({request.state},planning->model->getName()).at(request.state);
    for(const auto& joint:group->getVariableNames()) {
      require(all.count(joint)&&std::isfinite(all.at(joint)),"Stored state missing valid joint "+joint);target[joint]=all.at(joint);
    }
    // Arm-only moves leave the owner's existing gripper target untouched.
    if(replay||request.gripper_mode=="saved")for(const std::string side:{"left","right"})if(group_name==side+"_arm"||group_name=="both_arms") {
      const auto* fingers=planning->model->getJointModelGroup(side+"_gripper");
      require(fingers!=nullptr,"Selected gripper group unavailable");
      size_t present=0;for(const auto& joint:fingers->getVariableNames())present+=all.count(joint);
      if(present==0&&!replay)continue; // Older arm-only states remain compatible.
      require(present==fingers->getVariableNames().size(),"Stored state contains partial selected gripper");
      std::map<std::string,double> values;
      for(const auto& joint:fingers->getVariableNames()){require(std::isfinite(all.at(joint)),"Invalid saved gripper value");values[joint]=all.at(joint);}
      grippers.emplace_back(side+"_gripper",values);
    }
  }
  std::map<std::string,double> selected=target;for(const auto& entry:grippers)selected.insert(entry.second.begin(),entry.second.end());
  for(const auto& [joint,value]:selected) {
    const auto& bounds=planning->model->getVariableBounds(joint);
    require(std::isfinite(value)&&(!bounds.position_bounded_||(value>=bounds.min_position_&&value<=bounds.max_position_)),"Stored target outside robot bounds: "+joint);
  }
  for(const auto& [name,values]:grippers) {
    const auto first=name+"_joint1",second=name+"_joint2";
    if(planning->model->getJointModel(first)&&planning->model->getJointModel(first)->getType()==moveit::core::JointModel::PRISMATIC) {
      require(values.count(first)&&values.count(second),"Incomplete physical gripper target");validate_gripper(name.substr(0,name.find('_')),values.at(first),values.at(second));
    }
  }
  if(replay)for(const std::string side:{"left","right"})if(recording.arm==side||recording.arm=="both") {
    const auto first=side+"_gripper_joint1",second=side+"_gripper_joint2";
    if(planning->model->getJointModel(first)->getType()==moveit::core::JointModel::PRISMATIC) {
      const auto a=std::find(recording.joints.begin(),recording.joints.end(),first)-recording.joints.begin(),b=std::find(recording.joints.begin(),recording.joints.end(),second)-recording.joints.begin();
      for(const auto& point:recording.points)validate_gripper(side,point.positions[a],point.positions[b]);
    }
  }
  auto scene=request_scene(*planning,stop);
  if(!scene)return {};
  if(request.require_specimen) {
    // Use the same observed attachment as resume_pick_lift; preserve installed jaw assets.
    const auto tcp=request.group=="left_arm"?"left_tcp":"right_tcp";
    const auto& current=scene->getCurrentState();
    const auto* specimen=current.getAttachedBody("grasp_search_specimen");
    require(specimen && specimen->getAttachedLinkName()==tcp && !specimen->getShapes().empty(),
            std::string("Expected grasp_search_specimen attached to ")+tcp);
    std::vector<const moveit::core::AttachedBody*> attachments;
    current.getAttachedBodies(attachments);
    static const std::set<std::string> jaws={"left_gripper_left_asset","left_gripper_right_asset",
                                             "right_gripper_left_asset","right_gripper_right_asset"};
    for(const auto* body:attachments)
      require(body==specimen || jaws.count(body->getName()),"Unexpected additional payload: "+body->getName());
  }
  // Match the existing physical planning path: begin at the retained accepted
  // targets rather than replacing its continuous output state with encoders.
  {
    std::lock_guard<std::mutex> lock(mutex_);
    if(std::chrono::steady_clock::now()-targets_received_>1s)throw std::runtime_error("Retained targets are stale");
    if(targets_.name.size()!=targets_.position.size())throw std::runtime_error("Malformed retained targets");
    std::map<std::string,double> held;
    for(size_t i=0;i<targets_.name.size();i++)require(held.emplace(targets_.name[i],targets_.position[i]).second,"Duplicate retained joint");
    std::map<std::string,double> measured;
    if(!grippers.empty()||gripper) {
      const double age=(node_->now()-rclcpp::Time(measured_.header.stamp)).seconds();
      require(std::chrono::steady_clock::now()-measured_received_<500ms&&age>=0&&age<=.5,"Measured gripper state is stale");
      require(measured_.name.size()==measured_.position.size(),"Malformed measured state");
      for(size_t i=0;i<measured_.name.size();i++)require(measured.emplace(measured_.name[i],measured_.position[i]).second,"Duplicate measured joint");
    }
    std::vector<std::string> start_joints;
    if(candidate_motion)start_joints=group->getVariableNames();
    else for(const auto& [name,value]:selected)start_joints.push_back(name);
    for(const auto& joint:start_joints) {
      // Owner accepted_targets exposes gripper_motor radians; URDF finger
      // positions come only from the fresh measured model-coordinate source.
      const auto& values=joint.find("gripper")!=std::string::npos?measured:held;
      require(values.count(joint)&&std::isfinite(values.at(joint)),"Current state missing joint "+joint);
      scene->getCurrentStateNonConst().setVariablePosition(joint,values.at(joint));
    }
    normalize_measured_gripper_start(scene->getCurrentStateNonConst());
  }
  auto initial=std::make_unique<mtc::stages::FixedState>("Current retained target");initial->setState(scene);task->add(std::move(initial));
  std::shared_ptr<mtc::solvers::PlannerInterface> planner;
  if(gripper)planner=gripper_planner();
  else {require(planning->pipeline!=nullptr,"Arm planning pipeline unavailable");planner=planning->pipeline;}
  planner->setProperty("max_velocity_scaling_factor",request.velocity);
  planner->setProperty("max_acceleration_scaling_factor",request.acceleration);
  std::vector<const mtc::Stage*> approach_stages;
  if(merge) {
    auto merger=std::make_unique<mtc::Merger>("Merge disjoint arm paths");
    trajectory_processing::TimeParameterizationPtr timing=
        std::make_shared<MergeTiming>(request.velocity,request.acceleration);
    merger->setProperty("time_parameterization",timing);
    for(const auto& side:{std::string("left"),std::string("right")}) {
      const auto group_id=side+"_arm";
      auto move=std::make_unique<mtc::stages::MoveTo>("Plan "+side+" arm",planner);
      JointValues arm_goal;
      for(const auto& joint:planning->model->getJointModelGroup(group_id)->getVariableNames())
        arm_goal.emplace(joint,target.at(joint));
      move->setGroup(group_id);move->setGoal(arm_goal);move->setTimeout(5.);
      merger->add(std::move(move));
    }
    task->add(std::move(merger));
  } else if(candidate_motion) {
    const auto tcp=arm+"_tcp";
    require(scene->knowsFrameTransform("world") && planning->model->hasLinkModel(tcp),
            "Grasp world frame or arm TCP unavailable");
    std::unique_ptr<mtc::ParallelContainerBase> strategies;
    if(request.grasp_strategy=="fallbacks")strategies=std::make_unique<mtc::Fallbacks>("Ranked grasp fallbacks");
    else if(request.grasp_strategy=="alternatives")strategies=std::make_unique<mtc::Alternatives>("Grasp alternatives");
    else {
      require(request.grasp_strategy=="selected","Invalid grasp strategy");
      choices.resize(1);
    }
    auto cartesian=std::make_shared<mtc::solvers::CartesianPath>();
    cartesian->setStepSize(.005);cartesian->setMinFraction(1.);
    cartesian->setMaxVelocityScalingFactor(request.velocity);
    cartesian->setMaxAccelerationScalingFactor(request.acceleration);
    auto pose_stage=[&](const std::string& name,const mtc::solvers::PlannerInterfacePtr& solver,
                        const geometry_msgs::msg::PoseStamped& pose) {
      auto move=std::make_unique<mtc::stages::MoveTo>(name,solver);
      move->setGroup(group_name);move->setIKFrame(tcp);move->setGoal(pose);move->setTimeout(5.);
      move->setCostTerm(std::make_shared<mtc::cost::PathLength>());
      return move;
    };
    for(const auto& choice:choices) {
      auto branch=std::make_unique<mtc::SerialContainer>("Candidate #"+std::to_string(choice.index));
      branch->add(pose_stage("Move to pregrasp",planner,choice.pregrasp));
      auto approach=pose_stage("Cartesian approach",cartesian,choice.grasp);
      approach_stages.push_back(approach.get());
      branch->add(std::move(approach));
      if(strategies)strategies->add(std::move(branch));
      else task->add(std::move(branch));
    }
    if(strategies)task->add(std::move(strategies));
    task->setTimeout(30.);
    task->addTaskCallback([&](const mtc::Task&){if(stop)task->preempt();});
  } else {
    auto move=std::make_unique<mtc::stages::MoveTo>(state_name,planner);
    move->setGroup(group_name);move->setGoal(target);move->setTimeout(5.);task->add(std::move(move));
  }
  // Separate selected gripper stages preserve saved signed values while using
  // existing native controller groups; arm and gripper approach cannot jump.
  for(const auto& [name,values]:grippers) {
    auto interpolation=gripper_planner();
    interpolation->setMaxVelocityScalingFactor(request.velocity);interpolation->setMaxAccelerationScalingFactor(request.acceleration);
    auto fingers=std::make_unique<mtc::stages::MoveTo>("Restore "+name,interpolation);fingers->setGroup(name);fingers->setGoal(values);task->add(std::move(fingers));
  }
  if(stop)return {};
  // Planning has no motion side effect and a bounded stage timeout. A canceled
  // leaf waits for planning to finish and never dispatches its result.
  if(!task->plan(request.grasp_strategy=="alternatives"?choices.size():1) || task->solutions().empty()) {
    if(candidate_motion || merge) {
      std::ostringstream failures;task->explainFailure(failures);
      throw std::runtime_error("MTC planning failed for "+state_name+": "+failures.str());
    }
    throw std::runtime_error("MTC planning failed");
  }
  if(stop)return {};
  if(!healthy())throw std::runtime_error("Planning owner became unhealthy before execution");
  Execute::Goal goal;
  task->solutions().front()->toMsg(goal.solution,candidate_motion?&task->introspection():nullptr);
  if(merge) {
    require(!goal.solution.sub_trajectory.empty(),"Empty MTC Merger solution");
    const auto& path=goal.solution.sub_trajectory.back().trajectory.joint_trajectory;
    validate_arm_path(scene,path,group_name,stop);
    if(stop)return {};
    for(size_t j=0;j<path.joint_names.size();++j)
      require(std::abs(path.points.back().positions[j]-target.at(path.joint_names[j]))<=.001,
              "Merged trajectory missed stored target: "+path.joint_names[j]);
    const auto seconds=rclcpp::Duration(path.points.back().time_from_start).seconds();
    return "MTC planned merged left "+request.left_state+" and right "+request.right_state+
           " arm poses ("+std::to_string(seconds)+" s)";
  }
  std::string grasp_report;
  if(candidate_motion) {
    require(!goal.solution.sub_trajectory.empty(),"Empty MTC grasp solution");
    const auto& last=goal.solution.sub_trajectory.back();
    const auto& introspection=task->introspection();
    const auto it=std::find_if(approach_stages.begin(),approach_stages.end(),
        [&](const auto* stage){return introspection.stageId(stage)==last.info.stage_id;});
    require(it!=approach_stages.end(),"MTC solution does not end in a recognized candidate approach");
    const auto& winner=choices.at(std::distance(approach_stages.begin(),it));
    winner.check_age();
    const auto& approach=last.trajectory.joint_trajectory;
    require(approach.points.size()>=2,"Cartesian grasp approach is empty");
    validate_arm_path(scene,approach,group_name,stop);
    if(stop)return {};
    grasp_report="pregrasp and Cartesian approach for "+arm+" "+winner.description()+
        " ("+request.grasp_strategy+", solutions="+std::to_string(task->numSolutions())+
        ", cost="+std::to_string(task->solutions().front()->cost())+")";
    if(!request.execute_candidate)return "MTC planned "+grasp_report;
    const auto current=parse_grasp_candidates(grasp_service(candidate_service,5s,stop),arm);
    const auto end=request.grasp_strategy=="selected"?std::next(current.begin()):current.end();
    require(std::any_of(current.begin(),end,[&](const auto& entry){return winner.same_selection(entry);}),
            "Grasp candidate changed during planning; rerun the task");
  }
  Json prepared;Execute::Goal recorded_goal;
  if(replay) {
    const auto velocities=trajectory_velocities(recording);
    double scale=1./request.speed;
    for(size_t i=0;i+1<recording.points.size();i++) {
      if(stop)return {};
      const double dt=recording.points[i+1].time-recording.points[i].time;
      for(size_t j=0;j<recording.joints.size();j++) {
        const auto& bounds=planning->model->getVariableBounds(recording.joints[j]);
        require(bounds.velocity_bounded_&&bounds.max_velocity_>0&&bounds.acceleration_bounded_&&bounds.max_acceleration_>0,"Recording requires configured velocity and acceleration limits: "+recording.joints[j]);
        const auto coeff=cubic_coefficients(recording.points[i].positions[j],recording.points[i+1].positions[j],velocities[i][j],velocities[i+1][j],dt);
        const auto peak=cubic_peaks(coeff,dt);
        scale=std::max({scale,peak.first/std::min(2.5,bounds.max_velocity_),std::sqrt(peak.second/bounds.max_acceleration_)});
      }
    }
    require(std::isfinite(scale)&&recording.points.back().time*scale<=86400,"Replay timing exceeds supported duration");
    // Use the same monotone cubic as the downstream q/v sampler. Check every
    // segment at <=0.005 rad / 0.0005 m and <=20ms of recorded time, including all
    // endpoints, in the current scene after the planned approach.
    auto checked=scene->diff();for(const auto& [joint,value]:selected)checked->getCurrentStateNonConst().setVariablePosition(joint,value);
    for(size_t i=0;i+1<recording.points.size();i++) {
      if(stop)return {};
      const double dt=recording.points[i+1].time-recording.points[i].time;
      std::vector<std::array<double,4>> coeffs;double required_steps=std::max(1.,dt/.02);
      for(size_t j=0;j<recording.joints.size();j++) {
        coeffs.push_back(cubic_coefficients(recording.points[i].positions[j],recording.points[i+1].positions[j],velocities[i][j],velocities[i+1][j],dt));
        const double resolution=recording.joint_units[j]=="m"?.0005:.005;
        required_steps=std::max(required_steps,cubic_peaks(coeffs.back(),dt).first*dt/resolution);
      }
      for(const std::string side:{"left","right"})if(recording.arm==side||recording.arm=="both") {
        const auto first=side+"_gripper_joint1",second=side+"_gripper_joint2";
        if(planning->model->getJointModel(first)->getType()==moveit::core::JointModel::PRISMATIC) {
          const auto a=std::find(recording.joints.begin(),recording.joints.end(),first)-recording.joints.begin(),b=std::find(recording.joints.begin(),recording.joints.end(),second)-recording.joints.begin();
          std::array<double,4> difference;for(size_t k=0;k<4;k++)difference[k]=4.71238898038469/(gripper_range(side).second-gripper_range(side).first)*(coeffs[a][k]-coeffs[b][k]);
          require(cubic_abs_peak(difference)<=.02,"Interpolated gripper fingers exceed coupled motor tolerance");
        }
      }
      const size_t steps=static_cast<size_t>(std::ceil(required_steps));
      for(size_t n=0;n<=steps;n++) {
        if((n%128)==0&&stop)return {};
        auto& state=checked->getCurrentStateNonConst();
        for(size_t j=0;j<recording.joints.size();j++) {
          const double value=cubic_value(coeffs[j],double(n)/steps);const auto& bounds=planning->model->getVariableBounds(recording.joints[j]);
          require(!bounds.position_bounded_||(value>=bounds.min_position_-1e-10&&value<=bounds.max_position_+1e-10),"Recorded path exceeds joint bounds");
          state.setVariablePosition(recording.joints[j],value);
        }
        state.update();require(checked->isStateValid(state,"",false),"Recorded path collides or violates current scene constraints");
      }
    }
    moveit_task_constructor_msgs::msg::SubTrajectory sub;
    sub.info.comment="Measured teaching replay";
    auto& path=sub.trajectory.joint_trajectory;path.joint_names=recording.joints;
    for(size_t i=0;i<recording.points.size();i++) {
      trajectory_msgs::msg::JointTrajectoryPoint point;point.positions=recording.points[i].positions;
      point.velocities=velocities[i];for(auto& value:point.velocities)value/=scale;
      point.time_from_start=rclcpp::Duration::from_seconds(recording.points[i].time*scale);
      if(!path.points.empty())require(rclcpp::Duration(point.time_from_start)>rclcpp::Duration(path.points.back().time_from_start),"Recorded times are below native time resolution");
      path.points.push_back(std::move(point));
    }
    sub.scene_diff.is_diff=true;sub.scene_diff.robot_state.is_diff=true;
    sub.scene_diff.robot_state.joint_state.name=recording.joints;sub.scene_diff.robot_state.joint_state.position=recording.points.back().positions;
    // Native MTC reconstructs RobotTrajectory and drops arbitrary headers.
    // Coordinate exact split q/v/t trajectories through the existing proxy.
    const auto replay_id="replay-"+std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    prepared={{"op","prepare"},{"id",replay_id},{"ttl_s",5},{"controllers",Json::object()}};
    for(const std::string side:{"left","right"})if(recording.arm==side||recording.arm=="both")for(const std::string kind:{"arm","gripper"}) {
      Json component={{"joint_names",Json::array()},{"points",Json::array()}};std::vector<size_t> indices;
      for(size_t j=0;j<recording.joints.size();j++)if(recording.joints[j].rfind(side+"_",0)==0&&((kind=="gripper")== (recording.joints[j].find("gripper")!=std::string::npos))){indices.push_back(j);component["joint_names"].push_back(recording.joints[j]);}
      for(const auto& point:path.points) {
        Json row={{"time_from_start_s",point.time_from_start.sec+point.time_from_start.nanosec*1e-9},{"positions",Json::array()},{"velocities",Json::array()}};
        for(auto j:indices){row["positions"].push_back(point.positions[j]);row["velocities"].push_back(point.velocities[j]);}component["points"].push_back(std::move(row));
      }
      prepared["controllers"]["physical_"+side+"_"+kind+"_controller"]=std::move(component);
      sub.execution_info.controller_names.push_back("physical_"+side+"_"+kind+"_controller");
    }
    for(const auto& [joint,value]:selected)checked->getCurrentStateNonConst().setVariablePosition(joint,value);
    checked->getCurrentStateNonConst().update();checked->getPlanningSceneMsg(recorded_goal.solution.start_scene);recorded_goal.solution.sub_trajectory.push_back(std::move(sub));
  }
  if(stop)return {};
  if(!healthy())throw std::runtime_error("Planning owner became unhealthy before execution");
  dispatch(goal,stop);
  if(replay&&!stop) {
    try {
      prepare_replay(prepared,stop);
      if(!stop)dispatch(recorded_goal,stop);
    } catch(...) {
      try{prepare_replay({{"op","cancel"},{"id",prepared.at("id")}},stop);}catch(...){}throw;
    }
    prepare_replay({{"op","cancel"},{"id",prepared.at("id")}},stop);
  }
  if(candidate_motion && !stop)return "MTC executed "+grasp_report;
  return {};
}
void MotionContext::prepare_replay(const Json& request,const std::atomic_bool& stop) {
  const bool cancel=request.at("op")=="cancel";
  if(!cancel&&stop)return;
  auto call=std::make_shared<rcl_interfaces::srv::SetParameters::Request>();
  call->parameters.push_back(rclcpp::Parameter("request",request.dump()).to_parameter_msg());
  auto pending=replay_client_->async_send_request(call);const auto deadline=std::chrono::steady_clock::now()+5s;
  while(pending.wait_for(20ms)!=std::future_status::ready) {
    if(std::chrono::steady_clock::now()>deadline||(!cancel&&stop)) {
      replay_client_->remove_pending_request(pending);throw std::runtime_error("Timed replay coordinator response unavailable");
    }
  }
  const auto response=pending.get();
  require(response->results.size()==1&&response->results.front().successful,"Timed replay coordinator rejected preparation: "+(response->results.empty()?std::string("no result"):response->results.front().reason));
  if(!cancel)require(response->results.front().reason==request.at("id"),"Timed replay preparation id mismatch");
}
void MotionContext::dispatch(const Execute::Goal& goal,const std::atomic_bool& stop) {
  if(stop)return;
  if(!healthy())throw std::runtime_error("Planning owner became unhealthy before execution");
  std::shared_future<rclcpp_action::ClientGoalHandle<Execute>::SharedPtr> pending;
  try {pending=client_->async_send_goal(goal);}
  catch(const std::exception&) {
    mark_unresolved("native dispatch transport failed without a confirmed rejection");
    throw std::runtime_error("UNKNOWN: native dispatch outcome unavailable; replacement blocked");
  }
  const auto acceptance_deadline=std::chrono::steady_clock::now()+5s;
  bool acceptance_uncertain=false;
  while(pending.wait_for(20ms)!=std::future_status::ready) {
    if(std::chrono::steady_clock::now()>acceptance_deadline) {acceptance_uncertain=true;break;}
  }
  if(acceptance_uncertain) {
    // Keep a callback so acceptance arriving after the timeout is canceled.
    // The latch remains closed even if that later cancellation resolves.
    mark_unresolved("native goal acceptance timed out");
    std::thread([client=client_,pending]() mutable {
      if(pending.wait_for(24h)==std::future_status::ready) {
        try {auto late=pending.get();if(late)client->async_cancel_goal(late);}catch(...){}
      }
    }).detach();
    throw std::runtime_error("UNKNOWN: native goal acceptance timed out; replacement blocked");
  }
  rclcpp_action::ClientGoalHandle<Execute>::SharedPtr handle;
  try {handle=pending.get();}
  catch(const std::exception&) {
    mark_unresolved("native acceptance result unavailable");
    throw std::runtime_error("UNKNOWN: native acceptance outcome unavailable; replacement blocked");
  }
  if(!handle)throw std::runtime_error("Native MTC action rejected");
  guard_accepted_action([&](bool& confirmed_terminal) {
  auto terminal=client_->async_get_result(handle);
  double duration=0.;for(const auto& sub:goal.solution.sub_trajectory)if(!sub.trajectory.joint_trajectory.points.empty()) {
    const auto& time=sub.trajectory.joint_trajectory.points.back().time_from_start;duration+=time.sec+time.nanosec*1e-9;
  }
  const auto execution_deadline=std::chrono::steady_clock::now()+std::chrono::duration<double>(std::max(3600.,duration+60.));
  bool cancel_sent=false,health_failure=false;std::chrono::steady_clock::time_point cancel_deadline;
  while(terminal.wait_for(20ms)!=std::future_status::ready) {
    if(!cancel_sent && (stop || !healthy() || std::chrono::steady_clock::now()>execution_deadline)) {
      health_failure=!stop;
      try{client_->async_cancel_goal(handle);}catch(const std::exception& e){RCLCPP_ERROR(node_->get_logger(),"Native cancel request: %s",e.what());}
      cancel_sent=true;cancel_deadline=std::chrono::steady_clock::now()+15s;
    }
    if(cancel_sent && std::chrono::steady_clock::now()>cancel_deadline) {
      mark_unresolved("native action did not terminate after cancellation");
      throw std::runtime_error("UNKNOWN: native cancellation unconfirmed; replacement blocked");
    }
  }
  auto result=terminal.get();
  if(result.code!=rclcpp_action::ResultCode::SUCCEEDED && result.code!=rclcpp_action::ResultCode::CANCELED && result.code!=rclcpp_action::ResultCode::ABORTED)
    throw std::runtime_error("Native server lost terminal action state");
  confirmed_terminal=true;
  if(health_failure)throw MotionFailure(MotionPhase::MotionInterrupted,"Owner health/timeout interrupted native execution");
  if(stop && (result.code==rclcpp_action::ResultCode::CANCELED || result.code==rclcpp_action::ResultCode::SUCCEEDED))return;
  if(result.code!=rclcpp_action::ResultCode::SUCCEEDED || !result.result || result.result->error_code.val!=1)
    throw MotionFailure(MotionPhase::MotionInterrupted,"Native MTC execution failed");
  },[&]{client_->async_cancel_goal(handle);},[&]{mark_unresolved("accepted native action has no confirmed terminal result");});
}
} // namespace rebot_bt
