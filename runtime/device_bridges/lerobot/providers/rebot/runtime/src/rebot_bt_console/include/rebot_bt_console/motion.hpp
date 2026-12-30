#pragma once
#include "rebot_bt_console/trajectory.hpp"
#include "rebot_bt_console/pickup_admission.hpp"
#include "rebot_bt_console/planning_scene_factory.hpp"
#include "rebot_bt_console/planning_context.hpp"
#include <moveit/task_constructor/solvers/planner_interface.h>
#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/srv/set_parameters.hpp>
#include <rcl_interfaces/srv/set_parameters_atomically.hpp>
#include <rcl_interfaces/srv/list_parameters.hpp>
#include <rcl_interfaces/srv/get_parameters.hpp>
#include <rclcpp_action/rclcpp_action.hpp>
#include <moveit_task_constructor_msgs/action/execute_task_solution.hpp>
#include <moveit_msgs/msg/display_trajectory.hpp>
#include <moveit_msgs/srv/get_planning_scene.hpp>
#include <moveit/robot_model/robot_model.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <std_msgs/msg/string.hpp>
#include <warehouse_ros/database_loader.h>
#include <atomic>
#include <chrono>
#include <deque>
#include <functional>
#include <future>
#include <map>
#include <optional>
#include <mutex>
#include <string>
#include <vector>
namespace rebot_bt {
enum class MotionKind { StoredPose, Gripper, Replay, Merge, GraspModel, GraspDetect, GraspCandidate, MtcTransfer, MtcTask };
struct MotionRequest {
  MotionKind kind=MotionKind::StoredPose;
  std::string group,state,left_state,right_state;
  double velocity=.1,acceleration=.1;
  std::string operation,grasp_strategy="selected";
  std::string transfer_arm,source,destination,task_id,vision_backend;
  std::string mtc_spec,mtc_task_spec,node_id,run_id;
  // Internal provenance of the immediately preceding taught tray transfer.
  std::string tray_arm;
  int64_t revision=0;
  bool execute_candidate=false;
  bool require_specimen=false;
  std::string gripper_mode="preserve";
  std::string trajectory;double speed=1.;
};
class MotionContext {
public:
  using Execute=moveit_task_constructor_msgs::action::ExecuteTaskSolution;
  MotionContext(rclcpp::Node::SharedPtr node,bool simulation);
  bool ready() const;
  std::string readiness_error() const;
  std::string plan_readiness_error() const;
  std::string native_plan_readiness_error() const;
  bool unresolved() const {return unresolved_.load();}
  bool recovery_required() const {return recovery_required_.load();}
  std::string recovery_detail() const;
  void reconcile_recovery();
  std::string complete_specimen_task();
  std::vector<std::string> states();
  Json trajectories();
  // Runs in the leaf's worker. stop remains alive until this returns.
  std::string execute(const MotionRequest&,const std::atomic_bool& stop);
  void begin_tree(const PickupViews& views) {
    detected_runs_.clear(); pending_tray_arm_.clear(); specimen_work_=false; idle_index_=0;
    pickup_views_=views; fallback_blocked_=false;
  }
  void block_tree_fallback() { fallback_blocked_=true; }
  bool fallback_blocked() const { return fallback_blocked_; }
  void prime_idle();
  void stop_prime();
  const bool simulation;
private:
  // Accessed by the BT tick thread. Workers read the immutable view map.
  PickupViews pickup_views_;
  bool fallback_blocked_=false;
  void check_view_support(const MotionRequest&,const std::atomic_bool& stop);
  std::atomic_bool specimen_work_{false};
  bool healthy() const;
  using JointValues=std::map<std::string,double>;
  std::map<std::string,JointValues> read_states(const std::vector<std::string>& names,const std::string& robot);
  std::string grasp_service(const std::string& name,std::chrono::seconds timeout,const std::atomic_bool& stop);
  std::string transfer(const MotionRequest&,const std::atomic_bool& stop,std::string& accepted_job);
  struct NativePlan {
    MotionRequest request;
    std::weak_ptr<PlanningContext> context;
    std::shared_ptr<moveit_msgs::msg::PlanningScene> environment;
    Execute::Goal goal;
    std::map<uint32_t, NativeStageSpec> edits;
  };
  std::string plan_native_task(const MotionRequest&,const std::atomic_bool& stop,
                               NativePlan* prepared=nullptr, const JointValues& endpoint={});
  void start_prime(const MotionRequest&, const JointValues&);
  void prime_successor(const MotionRequest&, const JointValues&);
  void join_prime(const MotionRequest* consumer=nullptr);
  planning_scene::PlanningScenePtr request_scene(const PlanningContext&,const std::atomic_bool& stop,
                                                std::shared_ptr<moveit_msgs::msg::PlanningScene>* environment=nullptr);
  bool fresh_measured_locked() const;
  void transfer_status(const std_msgs::msg::String&);
  // The server accepts one tree at a time. Its leaves run serially.
  std::map<std::string,std::string> detected_runs_;
  std::string pending_tray_arm_;
  void dispatch(const Execute::Goal&,const std::atomic_bool& stop);
  void prepare_replay(const Json&,const std::atomic_bool& stop);
  void mark_unresolved(const std::string& reason);
  std::shared_ptr<PlanningContext> current_planning_context() const;
  std::shared_ptr<PlanningContext> sync_planning_context(const std::atomic_bool& stop);
  rclcpp::Node::SharedPtr node_;
  rclcpp::CallbackGroup::SharedPtr callbacks_;
  rclcpp_action::Client<Execute>::SharedPtr client_;
  rclcpp::Client<moveit_msgs::srv::GetPlanningScene>::SharedPtr scene_client_;
  rclcpp::Client<rcl_interfaces::srv::SetParameters>::SharedPtr replay_client_;
  rclcpp::Client<rcl_interfaces::srv::SetParametersAtomically>::SharedPtr transfer_client_,transfer_cancel_;
  rclcpp::Client<rcl_interfaces::srv::ListParameters>::SharedPtr config_list_;
  rclcpp::Client<rcl_interfaces::srv::GetParameters>::SharedPtr config_get_;
  std::shared_ptr<PlanningContext> planning_context_;
  struct NativeMtcPreview;
  // One speculative computation owns the native pipeline at a time.
  size_t idle_index_=0;
  std::string hints_version_;
  std::map<std::string,NativePlan> prepared_native_;
  std::atomic_bool cancel_prime_{false};
  std::string priming_spec_;
  std::future<std::optional<NativePlan>> priming_;
  std::shared_ptr<NativeMtcPreview> native_mtc_preview_;
  rclcpp::Publisher<moveit_msgs::msg::DisplayTrajectory>::SharedPtr native_path_pub_;
  mutable std::mutex planning_mutex_;
  std::string warehouse_,trajectory_directory_;
  std::unique_ptr<warehouse_ros::DatabaseLoader> warehouse_loader_;
  std::atomic_bool unresolved_{false},recovery_required_{false};
  mutable std::mutex mutex_,warehouse_mutex_,trajectory_mutex_;
  std::string recovery_detail_;
  std::map<std::string,std::pair<std::string,Json>> trajectory_cache_;
  std::string owner_health_error(bool* waiting_home=nullptr) const;
  std::string output_health_detail_="No owner status received";
  bool output_healthy_=false, waiting_home_=false;
  bool output_recoverable_=false;
  bool search_reconciled_=false;
  std::chrono::steady_clock::time_point search_received_{};
  std::chrono::steady_clock::time_point output_received_{},targets_received_{},measured_received_{};
  sensor_msgs::msg::JointState targets_,measured_;
  struct TransferStatus {
    std::string job_id,task_id,node_id,run_id,phase,detail;
    int64_t revision;
    bool busy,recovery;
    double timestamp;
    std::chrono::steady_clock::time_point received;
    std::string empty_home_arm;
  };
  std::deque<TransferStatus> transfer_statuses_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr output_sub_,transfer_sub_;
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr targets_sub_,measured_sub_;
};
} // namespace rebot_bt
