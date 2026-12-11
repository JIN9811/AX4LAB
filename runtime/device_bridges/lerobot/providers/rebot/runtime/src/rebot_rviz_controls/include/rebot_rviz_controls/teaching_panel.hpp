#pragma once
#include <rviz_common/panel.hpp>
#include <rclcpp/rclcpp.hpp>
#include <std_srvs/srv/set_bool.hpp>
#include <std_msgs/msg/string.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <rcl_interfaces/srv/set_parameters.hpp>
#include <QComboBox>
#include <QLineEdit>
#include <QPushButton>
#include <QLabel>
#include <QTimer>
#include <map>
#include "rebot_rviz_controls/teaching_status.hpp"
#include "rebot_rviz_controls/trajectory_status.hpp"
namespace rebot_rviz_controls {
class TeachingPanel : public rviz_common::Panel {
  Q_OBJECT
public:
  explicit TeachingPanel(QWidget* parent=nullptr);
  ~TeachingPanel() override;
private:
  using Teach=std_srvs::srv::SetBool;
  using Save=rcl_interfaces::srv::SetParameters;
  void refresh();
  void requestTeaching(bool start);
  void requestGripper(const std::string& side,bool opening);
  void savePose();
  void requestTrajectory(const QString& action);
  void refreshTrajectory(bool measured);
  rclcpp::Node::SharedPtr node_;
  rclcpp::executors::SingleThreadedExecutor executor_;
  std::map<std::string,rclcpp::Client<Teach>::SharedPtr> clients_;
  struct GripperControls {
    rclcpp::Client<Teach>::SharedPtr client;
    QPushButton *open=nullptr,*close=nullptr;
    QLabel* result=nullptr;
    bool pending=false;
    unsigned generation=0;
    int64_t request_id=0;
    std::chrono::steady_clock::time_point started{};
  };
  std::map<std::string,GripperControls> grippers_;
  rclcpp::Client<Teach>::SharedPtr pending_client_;
  rclcpp::Client<Save>::SharedPtr save_client_;
  rclcpp::Client<Save>::SharedPtr trajectory_client_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr trajectory_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr status_sub_;
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr measured_sub_;
  TeachingStatus hardware_;
  TrajectoryStatus trajectory_;
  QComboBox* arm_;
  QLineEdit* name_;
  QPushButton *start_,*save_,*end_;
  QLabel* status_;
  QPushButton *record_,*record_stop_,*record_cancel_;
  QLabel* record_status_;
  QTimer* timer_;
  bool pending_=false,saving_=false,awaiting_=false,request_start_=false,measurement_valid_=false;
  double measurement_stamp_=0.,request_stamp_=0.;
  std::chrono::steady_clock::time_point measurement_received_{},request_started_{};
  int64_t request_id_=0;
  unsigned generation_=0;
  QString requested_arm_,detail_;
  std::map<QString,bool> measurement_sides_;
  bool trajectory_pending_=false,trajectory_awaiting_=false;
  unsigned trajectory_generation_=0;
  int64_t trajectory_request_id_=0;
  int trajectory_revision_=0;
  QString trajectory_action_,trajectory_name_,trajectory_arm_,trajectory_id_,trajectory_instance_,trajectory_detail_;
  std::chrono::steady_clock::time_point trajectory_started_{};
};
}
