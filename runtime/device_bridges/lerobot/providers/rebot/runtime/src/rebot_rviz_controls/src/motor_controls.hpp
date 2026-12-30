#pragma once

#include <chrono>
#include <functional>
#include <QGroupBox>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/string.hpp>
#include <std_srvs/srv/set_bool.hpp>
#include <std_srvs/srv/trigger.hpp>

class QLabel;
class QPushButton;

namespace rebot_rviz_controls {

class MotorControls : public QGroupBox {
public:
  MotorControls(const rclcpp::Node::SharedPtr& node, QWidget* parent);
  void refresh();

private:
  using SetBool = std_srvs::srv::SetBool;
  using Trigger = std_srvs::srv::Trigger;
  enum class Request { None, TorqueOn, TorqueOff, Reset, Rearm };

  void acceptStatus(const std_msgs::msg::String& message);
  void request(Request action, const QPushButton& button);
  void send(Request action);
  void finish(bool success, const QString& message);
  rclcpp::Client<Trigger>::SharedPtr rearmClient() const;
  template<typename Service>
  void sendService(const typename rclcpp::Client<Service>::SharedPtr& client,
                   const typename Service::Request::SharedPtr& request);

  QPushButton* torque_on_;
  QPushButton* torque_off_;
  QPushButton* reset_;
  QLabel* status_;
  QLabel* request_status_;
  rclcpp::Client<SetBool>::SharedPtr torque_client_;
  rclcpp::Client<Trigger>::SharedPtr reset_client_;
  rclcpp::Client<Trigger>::SharedPtr hold_reset_client_;
  rclcpp::Client<Trigger>::SharedPtr rearm_client_;
  rclcpp::Client<Trigger>::SharedPtr operator_rearm_client_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr subscription_;
  double status_stamp_ = 0.0;
  double acknowledged_at_ = 0.0;
  bool waiting_rearm_ = false;
  bool torque_enabled_ = false;
  bool feedback_reset_available_ = false;
  bool isolated_reset_available_ = false;
  bool partial_reset_available_ = false;
  QString unconfirmed_;
  QString enable_issue_;
  bool arm_released_ = false;
  bool holding_ = false;
  QString fault_;
  Request pending_ = Request::None;
  std::chrono::steady_clock::time_point request_started_;
  std::function<void()> forget_request_;
  QString request_message_;
};

}  // namespace rebot_rviz_controls
