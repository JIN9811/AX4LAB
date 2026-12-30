#include "rebot_bt_console/motion.hpp"
#include "rebot_bt_console/idle_memory.hpp"
#include "rebot_bt_console/validation.hpp"
#include "rebot_bt_console/vla_leaf.hpp"
#include <behaviortree_ros2/tree_execution_server.hpp>
#include <behaviortree_cpp/action_node.h>
#include <behaviortree_cpp/decorator_node.h>
#include <nlohmann/json.hpp>
#include <rcl_interfaces/msg/parameter_type.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <atomic>
#include <thread>
using namespace std::chrono_literals;
namespace rebot_bt {
using Json=nlohmann::json;
using TaskClock=std::chrono::steady_clock;
using PauseBoundary=std::function<bool()>;
using TaskNow=std::function<TaskClock::time_point()>;
using PauseService=rcl_interfaces::srv::SetParametersAtomically;
enum class PauseState { Running, Pausing, Paused };

const char* pause_state_name(PauseState state) {
  switch(state) {
    case PauseState::Pausing:return "PAUSING";
    case PauseState::Paused:return "PAUSED";
    case PauseState::Running:return "RUNNING";
  }
  return "RUNNING";
}

class Wait final:public BT::StatefulActionNode {
public:
  Wait(const std::string& name,const BT::NodeConfig& config,PauseBoundary at_pause_boundary,TaskNow task_now)
    :StatefulActionNode(name,config),at_pause_boundary_(std::move(at_pause_boundary)),task_now_(std::move(task_now)){}
  static BT::PortsList providedPorts(){return {BT::InputPort<double>("seconds")};}
  BT::NodeStatus executeTick() override {
    if(at_pause_boundary_())return BT::NodeStatus::RUNNING;
    return StatefulActionNode::executeTick();
  }
  BT::NodeStatus onStart() override {
    const auto seconds=getInput<double>("seconds").value();
    end_=task_now_()+std::chrono::duration<double>(seconds);
    return seconds==0?BT::NodeStatus::SUCCESS:BT::NodeStatus::RUNNING;
  }
  BT::NodeStatus onRunning() override {return task_now_()>=end_?BT::NodeStatus::SUCCESS:BT::NodeStatus::RUNNING;}
  void onHalted() override {}
private:
  PauseBoundary at_pause_boundary_;
  TaskNow task_now_;
  std::chrono::time_point<TaskClock,std::chrono::duration<double>> end_;
};
class RepeatFor final:public BT::DecoratorNode {
public:
  RepeatFor(const std::string& name,const BT::NodeConfig& config,TaskNow task_now)
    :DecoratorNode(name,config),task_now_(std::move(task_now)){}
  static BT::PortsList providedPorts(){return {BT::InputPort<double>("seconds")};}
  BT::NodeStatus tick() override {
    if(status()==BT::NodeStatus::IDLE)end_=task_now_()+std::chrono::duration<double>(getInput<double>("seconds").value());
    setStatus(BT::NodeStatus::RUNNING);
    const auto result=child_node_->executeTick();
    if(result==BT::NodeStatus::SUCCESS) {
      resetChild();
      return task_now_()>=end_?BT::NodeStatus::SUCCESS:BT::NodeStatus::RUNNING;
    }
    if(result==BT::NodeStatus::FAILURE || result==BT::NodeStatus::SKIPPED) {resetChild();return result;}
    return BT::NodeStatus::RUNNING;
  }
private:
  TaskNow task_now_;
  std::chrono::time_point<TaskClock,std::chrono::duration<double>> end_;
};
class MotionLeaf final:public BT::StatefulActionNode {
public:
  using Report=std::function<void(const std::string&,bool,const std::string&,const MotionOutcome&)>;
  using RunId=std::function<std::string()>;
  MotionLeaf(const std::string& name,const BT::NodeConfig& config,std::shared_ptr<MotionContext> context,
             MotionKind kind,PauseBoundary at_pause_boundary,Report report,RunId printer_pick_run)
    :StatefulActionNode(name,config),context_(context),kind_(kind),
     at_pause_boundary_(std::move(at_pause_boundary)),report_(std::move(report)),
     printer_pick_run_(std::move(printer_pick_run)){}
  ~MotionLeaf() override {stop_=true;if(worker_.joinable())worker_.join();}
  static BT::PortsList providedPorts(){return {
    BT::InputPort<std::string>("group"),BT::InputPort<std::string>("state"),
    BT::InputPort<double>("velocity",.1,""),BT::InputPort<double>("acceleration",.1,""),
    BT::InputPort<std::string>("left_state"),BT::InputPort<std::string>("right_state"),
    BT::InputPort<std::string>("strategy","selected","Grasp candidate planning strategy"),
    BT::InputPort<std::string>("operation","plan","MTC operation"),BT::InputPort<std::string>("mode","plan","Grasp plan or execution"),
    BT::InputPort<std::string>("payload","any","Required planning scene attachment"),
    BT::InputPort<std::string>("gripper_mode","preserve","Gripper handling for stored poses"),
    BT::InputPort<std::string>("arm"),BT::InputPort<std::string>("command"),
    BT::InputPort<std::string>("source"),BT::InputPort<std::string>("destination"),
    BT::InputPort<std::string>("printer"),
    BT::InputPort<std::string>("vision_backend","graspnet","Printer pick perception backend"),
    BT::InputPort<std::string>("through_home_to"),
    BT::InputPort<std::string>("task_id"),BT::InputPort<int64_t>("revision"),
    BT::InputPort<std::string>("mtc_spec"),BT::InputPort<std::string>("mtc_task_spec"),
    BT::InputPort<std::string>("trajectory"),BT::InputPort<double>("speed",1.,"")};}
  BT::NodeStatus executeTick() override {
    // Keep an undispatched leaf idle while its parent waits for resume.
    if(status()==BT::NodeStatus::IDLE && at_pause_boundary_())return BT::NodeStatus::RUNNING;
    return StatefulActionNode::executeTick();
  }
  BT::NodeStatus onStart() override {
    if(context_->unresolved() || context_->recovery_required())return BT::NodeStatus::FAILURE;
    stop_=false;done_=false;failed_=false;stop_fallback_=false;
    MotionRequest request;request.kind=kind_;
    if(kind_==MotionKind::GraspModel) {
      request.operation=getInput<std::string>("operation").value();
    } else if(kind_==MotionKind::GraspDetect) {
      request.group=getInput<std::string>("group").value();
    } else if(kind_==MotionKind::MtcTask) {
      request.operation=getInput<std::string>("operation").value();
      request.velocity=getInput<double>("velocity").value();
      request.acceleration=getInput<double>("acceleration").value();
      request.mtc_task_spec=getInput<std::string>("mtc_task_spec").value();
      request.node_id=name();
    } else if(kind_==MotionKind::MtcTransfer) {
      request.transfer_arm=getInput<std::string>("arm").value();
      request.source=getInput<std::string>(printer_pick_run_?"printer":"source").value();
      request.destination=printer_pick_run_?"held_home":getInput<std::string>("destination").value();
      request.operation=getInput<std::string>("operation").value();
      if(request.destination=="held_home") request.vision_backend=getInput<std::string>("vision_backend").value();
      if(const auto state=getInput<std::string>("through_home_to")) request.state=*state;
      if(!context_->simulation) {
        request.task_id=getInput<std::string>("task_id").value();
        request.revision=getInput<int64_t>("revision").value();
        if(printer_pick_run_) {
          request.vision_backend=getInput<std::string>("vision_backend").value();
          request.node_id=name();
          request.run_id=printer_pick_run_();
        } else if(const auto spec=getInput<std::string>("mtc_spec")) {
          request.mtc_spec=*spec;
          request.node_id=name();
        }
      }
    } else if(kind_==MotionKind::Replay) {
      request.trajectory=getInput<std::string>("trajectory").value();request.speed=getInput<double>("speed").value();
    } else if(kind_==MotionKind::Gripper) {
      request.group=getInput<std::string>("arm").value()+"_gripper";
      request.state=getInput<std::string>("command").value()=="open"?"open":"closed";
    } else if(kind_==MotionKind::Merge) {
      request.group="both_arms";
      request.left_state=getInput<std::string>("left_state").value();
      request.right_state=getInput<std::string>("right_state").value();
      request.velocity=getInput<double>("velocity").value();
      request.acceleration=getInput<double>("acceleration").value();
    } else {
      request.group=getInput<std::string>("group").value();
      request.velocity=getInput<double>("velocity").value();request.acceleration=getInput<double>("acceleration").value();
      if(kind_==MotionKind::GraspCandidate) {
        request.grasp_strategy=getInput<std::string>("strategy").value();
        request.execute_candidate=getInput<std::string>("mode").value()=="execute";
      } else {
        request.state=getInput<std::string>("state").value();
        request.require_specimen=getInput<std::string>("payload").value()=="specimen";
        request.gripper_mode=getInput<std::string>("gripper_mode").value();
      }
    }
    worker_=std::thread([this,request]{
      try {
        auto message=context_->execute(request,stop_);
        if(!stop_ && !message.empty())report_(name(),true,message,{});
      }
      catch(const MotionFailure& e){failure(e.what(),e.outcome);}
      catch(const std::exception& e){failure(e.what());}
      catch(...){failure("Unexpected motion worker failure",{MotionPhase::MotionUnknown,{}});}
      done_=true;
    });
    return BT::NodeStatus::RUNNING;
  }
  BT::NodeStatus onRunning() override {
    if(!done_)return BT::NodeStatus::RUNNING;
    if(worker_.joinable())worker_.join();
    if(stop_fallback_) {
      // FAILURE would tick the next Fallback child in this very tick.
      // Leave this leaf running until onLoopAfterTick fails the entire tree.
      // The worker has already reported the failed node and its first cause.
      context_->block_tree_fallback();
      return BT::NodeStatus::RUNNING;
    }
    return failed_?BT::NodeStatus::FAILURE:BT::NodeStatus::SUCCESS;
  }
  void onHalted() override {stop_=true;if(worker_.joinable())worker_.join();}
private:
  void failure(const std::string& detail,MotionOutcome outcome={}) {
    if(context_->unresolved())outcome.phase=MotionPhase::MotionUnknown;
    else if(context_->recovery_required())outcome.phase=MotionPhase::RecoveryRequired;
    stop_fallback_=outcome.block_fallback();
    failed_=true;
    report_(name(),false,detail,outcome);
  }
  std::shared_ptr<MotionContext> context_;MotionKind kind_;PauseBoundary at_pause_boundary_;Report report_;
  RunId printer_pick_run_;
  bool stop_fallback_=false; // worker writes, tick thread reads after join
  std::thread worker_;std::atomic_bool stop_{false},done_{false},failed_{false};
};
class Server final:public BT::TreeExecutionServer {
public:
  explicit Server(const rclcpp::Node::SharedPtr& node):TreeExecutionServer(node) {
    auto get=[&](const std::string& key,const std::string& value) {
      if(!node->has_parameter(key))node->declare_parameter(key,value);
      return node->get_parameter(key).as_string();
    };
    mode_=get("mode","simulation");require(mode_=="simulation" || mode_=="planning","mode must be simulation or planning");
    get("warehouse_host","/workspace/.runtime/warehouse/moveit.sqlite3");get("warehouse_plugin","warehouse_ros_sqlite::DatabaseConnection");
    get("teaching_trajectory_directory","/workspace/.runtime/teaching-trajectories");
    if(!node->has_parameter("warehouse_port"))node->declare_parameter("warehouse_port",0);
    require(node->get_parameter("plugins").as_string_array().empty() && node->get_parameter("behavior_trees").as_string_array().empty(),"External plugins/trees are forbidden");
    context_=std::make_shared<MotionContext>(node,mode_=="simulation");
    events_=node->create_publisher<std_msgs::msg::String>("/bt_console/events",100);
    info_=node->create_service<std_srvs::srv::Trigger>("/bt_console/info",[this](const std_srvs::srv::Trigger::Request::SharedPtr, std_srvs::srv::Trigger::Response::SharedPtr response){
      const auto plan_error=context_->plan_readiness_error();
      const auto native_plan_error=context_->native_plan_readiness_error();
      const auto ready_error=context_->readiness_error();
      std::lock_guard<std::mutex> lock(run_mutex_);
      auto info=Json({{"runtime_build_id",REBOT_RUNTIME_BUILD_ID},{"mode",mode_},{"busy",busy_},{"ready",ready_error.empty()},{"message",ready_error},
                      {"recovery_required",context_->recovery_required()},{"unresolved",context_->unresolved()},
                      {"plan_ready",plan_error.empty()},{"plan_ready_message",plan_error},
                      {"native_plan_ready",native_plan_error.empty()},{"native_plan_ready_message",native_plan_error}});
      if(!run_id_.empty())info.update(pause_info_locked());
      response->success=true;response->message=info.dump();
    });
    reconcile_=node->create_service<std_srvs::srv::Trigger>("/bt_console/reconcile",[this](const std_srvs::srv::Trigger::Request::SharedPtr, std_srvs::srv::Trigger::Response::SharedPtr response){
      try {
        std::lock_guard<std::mutex> lock(run_mutex_);
        require(!busy_,"Finish stopping the active task before recovery");
        context_->reconcile_recovery();
        response->success=true;response->message="Recovery complete; no trajectory dispatched";
      }catch(const std::exception& e){response->message=e.what();}
    });
    pause_=node->create_service<PauseService>("/bt_console/pause",[this](PauseService::Request::SharedPtr request,
                                                                       PauseService::Response::SharedPtr response){
      handle_pause(*request,*response);
    });
    states_=node->create_service<std_srvs::srv::Trigger>("/bt_console/list_states",[this](const std_srvs::srv::Trigger::Request::SharedPtr, std_srvs::srv::Trigger::Response::SharedPtr response){
      try {response->message=Json({{"states",context_->states()}}).dump();response->success=true;}
      catch(const std::exception& e){response->success=false;response->message=Json({{"states",Json::array()},{"error",e.what()}}).dump();}
    });
    trajectories_=node->create_service<std_srvs::srv::Trigger>("/bt_console/list_trajectories",[this](const std_srvs::srv::Trigger::Request::SharedPtr, std_srvs::srv::Trigger::Response::SharedPtr response){
      try {response->message=context_->trajectories().dump();response->success=true;}
      catch(const std::exception& e){response->success=false;response->message=Json({{"trajectories",Json::array()},{"message",e.what()}}).dump();}
    });
    // Prevent dynamic plugin loading and mode/warehouse/model changes during a run.
    parameter_guard_=node->add_on_set_parameters_callback([](const auto&){
      rcl_interfaces::msg::SetParametersResult result;result.successful=false;result.reason="Runtime configuration is immutable; restart idle runtime to change it";return result;
    });
    executeRegistration();
    memory_timer_=node->create_wall_timer(std::chrono::seconds(1),[this,logger=node->get_logger()] {
      std::unique_lock<std::mutex> lock(run_mutex_,std::try_to_lock);
      if(!lock.owns_lock())return;
      if(!busy_ && !context_->simulation) context_->prime_idle();
      memory_.poll(!busy_,IdleMemory::Clock::now(),[&] {
        const auto result=reclaim_unused_heap();
        if(result.attempted)RCLCPP_INFO(logger,
          "Idle heap reclaim: free_mib=%.1f elapsed_ms=%.2f; live plans/models retained",
          result.free_bytes/1048576.,result.milliseconds);
      });
    });
    RCLCPP_INFO(node->get_logger(),"Rebot Tasks ready in %s mode; no auto-run",mode_.c_str());
  }
  ~Server() override { joinExecutionThread(); context_->stop_prime(); subscribers_.clear(); }
protected:
  bool enableGroot2() const override {return false;}
  void registerNodesIntoFactory(BT::BehaviorTreeFactory& f) override {
    if(registered_)return;
    const PauseBoundary boundary=[this]{return at_pause_boundary();};
    const TaskNow task_now=[this]{return active_task_time();};
    f.registerNodeType<Wait>("RebotWait",boundary,task_now);
    f.registerBuilder<VlaLeaf>("VLA",[this,boundary](const std::string& name,const BT::NodeConfig& config){
      return std::make_unique<VlaLeaf>(name,config,boundary,
        [this]{std::lock_guard<std::mutex> lock(run_mutex_);return run_id_;},
        [this](const auto& id,const auto& status,const auto& message){
          if(status=="FAILURE")report_motion_failure(id,message,{});
          else publish("vla",id,status,message);
        },context_->simulation);
    });
    f.registerNodeType<RepeatFor>("RepeatFor",task_now);
    auto register_motion=[&](const std::string& type,MotionKind kind,MotionLeaf::RunId printer_pick_run={}){
      f.registerBuilder<MotionLeaf>(type,[this,kind,boundary,printer_pick_run](const std::string& name,const BT::NodeConfig& config){
        return std::make_unique<MotionLeaf>(name,config,context_,kind,boundary,[this](const auto& id,bool success,const auto& message,const auto& outcome){
          if(success)publish("node",id,"SUCCESS",message);
          else report_motion_failure(id,message,outcome);
        },printer_pick_run);
      });
    };
    register_motion("RebotMoveTo",MotionKind::StoredPose);
    register_motion("RebotGripper",MotionKind::Gripper);
    register_motion("ReplayTrajectory",MotionKind::Replay);
    register_motion("MtcMerge",MotionKind::Merge);
    register_motion("GraspModel",MotionKind::GraspModel);
    register_motion("GraspDetect",MotionKind::GraspDetect);
    register_motion("GraspCandidate",MotionKind::GraspCandidate);
    register_motion("MtcTransfer",MotionKind::MtcTransfer);
    register_motion("MoveUntilContact",MotionKind::MtcTransfer);
    register_motion("ForceControlledMove",MotionKind::MtcTransfer);
    register_motion("MtcPrinterPick",MotionKind::MtcTransfer,[this] {
      std::lock_guard<std::mutex> lock(run_mutex_);
      return run_id_;
    });
    register_motion("MtcTask",MotionKind::MtcTask);
    registered_=true;
  }
  bool onGoalReceived(const std::string& tree_id,const std::string& payload) override {
    std::lock_guard<std::mutex> lock(run_mutex_);
    if(busy_)return false;
    memory_.activity();
    try {
      require(payload.size()<=1024*1024,"Payload too large");
      auto body=Json::parse(payload);require(body.is_object() && body.size()==2 && body.contains("run_id") && body.contains("xml"),"Expected run_id and xml only");
      auto run=body.at("run_id").get<std::string>(),xml=body.at("xml").get<std::string>();require(identifier(run),"Invalid run_id");
      const auto validation=validate_xml(xml,tree_id,mode_=="planning");
      if(validation.contains_native_run)require(!context_->simulation,"MTC run requires the physical planning runtime");
      if(!validation.plan_only()) {
        const auto error=context_->readiness_error();
        require(error.empty(),error);
      }
      if(validation.contains_transfer_plan) {
        const auto error=context_->plan_readiness_error();
        require(error.empty(),error);
      }
      if(validation.contains_native_plan || validation.contains_native_run) {
        const auto error=context_->native_plan_readiness_error();
        require(error.empty(),error);
      }
      subscribers_.clear();factory().clearRegisteredBehaviorTrees();factory().registerBehaviorTreeFromText(xml);
      auto check=factory().createTree(tree_id); // constructors have no execution side effects
      context_->begin_tree(validation.pickup_views);
      run_id_=std::move(run);
      plan_only_=validation.plan_only() && validation.contains_native_plan;
      last_motion_failure_.clear();
      pause_state_=PauseState::Running;
      pause_revision_=0;
      paused_time_=TaskClock::duration::zero();
      busy_=true;
      return true;
    }catch(const std::exception& e) {
      RCLCPP_WARN(node()->get_logger(),"Rejected task: %s",e.what());return false;
    }
  }
  void onTreeCreated(BT::Tree& tree) override {
    for(const auto& subtree:tree.subtrees)for(const auto& n:subtree->nodes) {
      const auto id=n->name();
      subscribers_.push_back(n->subscribeToStatusChange([this,id](auto,const auto&,auto,auto status){publish("node",id,BT::toStr(status));}));
    }
    publish("run","","RUNNING",plan_only_?"Native MTC planning only":
        mode_=="simulation"?"Workflow simulation only; no kinematic or physical validation":"Planning and native MTC execution");
  }
  std::optional<BT::NodeStatus> onLoopAfterTick(BT::NodeStatus) override {
    if(context_->unresolved() || context_->recovery_required() || context_->fallback_blocked())
      return BT::NodeStatus::FAILURE;
    return std::nullopt;
  }
  std::optional<std::string> onTreeExecutionCompleted(BT::NodeStatus status,bool canceled) override {
    std::lock_guard<std::mutex> lock(run_mutex_);
    // BT.ROS2 uses the same stop callback for an operator cancel (RUNNING)
    // and an onLoopAfterTick abort (FAILURE). Preserve the failing node.
    canceled = canceled && status != BT::NodeStatus::FAILURE;
    std::string message;
    if(context_->unresolved())message="UNKNOWN: native action unresolved; replacement blocked until operator reconciliation";
    else if(context_->recovery_required())message="RECOVERY_REQUIRED: "+context_->recovery_detail();
    else if(canceled)message="Canceled: active work halted and native action terminal confirmed";
    else if(status==BT::NodeStatus::FAILURE) {
      message=last_motion_failure_.empty()?"Behavior tree failed":last_motion_failure_;
    }
    else if(plan_only_)message=std::string("MTC planning ")+BT::toStr(status);
    else if(mode_=="simulation")message=std::string("Workflow simulation ")+BT::toStr(status)+"; no kinematic/path success is claimed";
    else {
      message=std::string("MTC task ")+BT::toStr(status);
      if(status==BT::NodeStatus::SUCCESS) {
        const auto cleanup=context_->complete_specimen_task();
        if(!cleanup.empty())message+="; "+cleanup;
      }
    }
    publish_locked("run","",context_->unresolved() || context_->recovery_required()?"FAILURE":canceled?"IDLE":BT::toStr(status),message);
    run_id_.clear();
    busy_=context_->unresolved();
    memory_.activity();
    return message;
  }
private:
  void handle_pause(const PauseService::Request& request,PauseService::Response& response) {
    using ParameterType=rcl_interfaces::msg::ParameterType;
    response.result.successful=false;
    response.result.reason="Expected a string run_id and a boolean paused";
    if(request.parameters.size()!=2)return;
    const auto* run=&request.parameters[0];
    const auto* paused=&request.parameters[1];
    if(run->name=="paused")std::swap(run,paused);
    if(run->name!="run_id" || run->value.type!=ParameterType::PARAMETER_STRING ||
       paused->name!="paused" || paused->value.type!=ParameterType::PARAMETER_BOOL)return;
    std::lock_guard<std::mutex> lock(run_mutex_);
    if(run_id_.empty() || run_id_!=run->value.string_value) {
      response.result.reason="No matching active Tasks run";
      return;
    }
    if(paused->value.bool_value && pause_state_==PauseState::Running) {
      set_pause_state_locked(PauseState::Pausing);
    } else if(!paused->value.bool_value && pause_state_!=PauseState::Running) {
      if(pause_state_==PauseState::Paused)paused_time_+=TaskClock::now()-paused_at_;
      set_pause_state_locked(PauseState::Running);
    }
    response.result.successful=true;
    response.result.reason=pause_info_locked().dump();
  }
  bool at_pause_boundary() {
    std::lock_guard<std::mutex> lock(run_mutex_);
    if(pause_state_==PauseState::Pausing) {
      paused_at_=TaskClock::now();
      set_pause_state_locked(PauseState::Paused);
    }
    return pause_state_==PauseState::Paused;
  }
  TaskClock::time_point active_task_time() {
    std::lock_guard<std::mutex> lock(run_mutex_);
    const auto now=pause_state_==PauseState::Paused?paused_at_:TaskClock::now();
    return now-paused_time_;
  }
  Json pause_info_locked() const {
    return {{"run_id",run_id_},{"pause_state",pause_state_name(pause_state_)},{"pause_revision",pause_revision_}};
  }
  void set_pause_state_locked(PauseState state) {
    pause_state_=state;
    ++pause_revision_;
    publish_locked("pause","",pause_state_name(state),"");
  }
  void report_motion_failure(const std::string& id,const std::string& message,const MotionOutcome& outcome) {
    std::lock_guard<std::mutex> lock(run_mutex_);
    last_motion_failure_=id+": "+message;
    publish_locked("node",id,"FAILURE",message,outcome);
  }
  void publish(const std::string& event,const std::string& node_id,const std::string& status,const std::string& message="") {
    std::lock_guard<std::mutex> lock(run_mutex_);
    publish_locked(event,node_id,status,message);
  }
  void publish_locked(const std::string& event,const std::string& node_id,const std::string& status,
                      const std::string& message,const MotionOutcome& outcome={}) {
    auto data=Json({{"run_id",run_id_},{"event",event},{"node_id",node_id},{"status",status},{"message",message}});
    if(event=="pause")data["pause_revision"]=pause_revision_;
    if(outcome.phase!=MotionPhase::None) {
      data["motion_outcome"]={{"phase",outcome.name()}};
      if(!outcome.job_id.empty())data["motion_outcome"]["job_id"]=outcome.job_id;
    }
    std_msgs::msg::String msg;msg.data=data.dump();events_->publish(msg);
  }
  std::string mode_,run_id_,last_motion_failure_;std::mutex run_mutex_;bool registered_=false,busy_=false,plan_only_=false;
  PauseState pause_state_=PauseState::Running;
  uint64_t pause_revision_=0;
  TaskClock::time_point paused_at_;
  TaskClock::duration paused_time_{};
  std::shared_ptr<MotionContext> context_;
  IdleMemory memory_;
  rclcpp::TimerBase::SharedPtr memory_timer_;
  std::vector<BT::TreeNode::StatusChangeSubscriber> subscribers_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr events_;
  rclcpp::Service<std_srvs::srv::Trigger>::SharedPtr info_,states_,trajectories_,reconcile_;
  rclcpp::Service<PauseService>::SharedPtr pause_;
  rclcpp::node_interfaces::OnSetParametersCallbackHandle::SharedPtr parameter_guard_;
};
}
int main(int argc,char** argv) {
  rclcpp::init(argc,argv);
  try {
    auto options=rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true);
    options.append_parameter_override("action_name","/bt_console/execute_tree");
    auto node=std::make_shared<rclcpp::Node>("bt_console",options);
    auto server=std::make_shared<rebot_bt::Server>(node);
    rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(),4);executor.add_node(node);executor.spin();
  }catch(const std::exception& e){std::cerr<<"BT console startup failed: "<<e.what()<<std::endl;rclcpp::shutdown();return 1;}
  rclcpp::shutdown();return 0;
}
