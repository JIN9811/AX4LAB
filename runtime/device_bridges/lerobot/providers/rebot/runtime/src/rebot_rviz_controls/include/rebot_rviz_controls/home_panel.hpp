#pragma once
#include <rviz_common/panel.hpp>
#include <rclcpp/rclcpp.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <std_srvs/srv/set_bool.hpp>
#include <std_msgs/msg/string.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <QCheckBox>
#include <QComboBox>
#include <QJsonObject>
#include <QPushButton>
#include <QLabel>
#include <QTimer>
#include <map>
#include "rebot_rviz_controls/home_goal_sync.hpp"
#include "rebot_rviz_controls/display_retention.hpp"
namespace rebot_rviz_controls {
class MotorControls;
class VisionControls;
class HomePanel : public rviz_common::Panel {
  Q_OBJECT
public:
  explicit HomePanel(QWidget* parent=nullptr);
  ~HomePanel() override;
private:
  using Trigger=std_srvs::srv::Trigger;
  using SetBool=std_srvs::srv::SetBool;
  enum class RecoveryRequest {None,Config,Start,Cancel};
  void requestHome();
  void refresh();
  void refreshRecovery();
  bool acceptRecoveryStatus(const QJsonObject& state);
  void readRecoveryStatus();
  void setRecoveryEnabled(bool enabled);
  void requestRecovery(bool cancel);
  void beginRecoveryRequest(RecoveryRequest request);
  void removeRecoveryRequest();
  void finishRecoveryRequest(unsigned generation,bool success,const QString& message);
  void synchronizeGoal(const QStringList& sides, const std::map<std::string,double>* measured=nullptr);
  void followMeasuredGrasp();
  HomeGoalSync goal_sync_;
  DisplayRetention display_retention_;
  void clearCompletedVisuals();
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr task_events_;
  rclcpp::Node::SharedPtr node_;
  rclcpp::executors::SingleThreadedExecutor executor_;
  std::map<std::string,rclcpp::Client<Trigger>::SharedPtr> clients_;
  rclcpp::Client<Trigger>::SharedPtr pending_client_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr subscription_;
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr measured_subscription_;
  std::map<std::string,double> measured_;
  double measured_stamp_=0.;
  QString grasp_side_;
  QString final_grasp_side_;
  QComboBox* arm_;
  QPushButton* home_;
  QLabel* status_;
  QTimer* timer_;
  QTimer* memory_timer_;
  bool memory_reclaim_pending_=true;
  MotorControls* motor_controls_;
  VisionControls* vision_controls_;
  bool busy_=true, recovery_=false, pending_=false, awaiting_status_=false;
  double stamp_=0.;
  int64_t request_id_=0;
  unsigned request_generation_=0;
  std::chrono::steady_clock::time_point request_started_;
  QString detail_,request_error_;
  rclcpp::Client<SetBool>::SharedPtr recovery_config_client_;
  rclcpp::Client<Trigger>::SharedPtr recovery_start_client_,recovery_cancel_client_,recovery_status_client_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr recovery_subscription_;
  QCheckBox* recovery_enabled_;
  QPushButton* recover_home_;
  QPushButton* recovery_cancel_;
  QLabel* recovery_status_;
  bool recovery_known_=false,recovery_enabled_confirmed_=false,recovery_available_=false,recovery_busy_=false;
  bool recovery_uncertain_=false,recovery_read_pending_=false;
  double recovery_stamp_=0.,recovery_confirmation_after_=0.;
  RecoveryRequest recovery_request_=RecoveryRequest::None;
  RecoveryRequest recovery_unconfirmed_request_=RecoveryRequest::None;
  int64_t recovery_request_id_=-1,recovery_read_id_=-1;
  unsigned recovery_generation_=0,recovery_read_generation_=0;
  std::chrono::steady_clock::time_point recovery_started_,recovery_read_started_,recovery_next_read_;
  QString recovery_detail_,recovery_notice_;
};
}
