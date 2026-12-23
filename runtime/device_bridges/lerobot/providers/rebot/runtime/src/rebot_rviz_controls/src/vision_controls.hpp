#pragma once
#include <QWidget>
#include <QJsonObject>
#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/srv/set_parameters_atomically.hpp>
#include <std_msgs/msg/string.hpp>
#include <map>
class QLabel;
class QPushButton;
namespace rebot_rviz_controls {
class VisionControls : public QWidget {
public:
  VisionControls(const rclcpp::Node::SharedPtr& node, QWidget* parent);
  void refresh();
private:
  using Config=rcl_interfaces::srv::SetParametersAtomically;
  struct Row { QLabel* state; QPushButton* connect; QPushButton* disconnect; };
  void configure(const QString& camera, const QString& mode);
  std::map<QString,Row> rows_;
  rclcpp::Client<Config>::SharedPtr client_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr subscription_;
  QJsonObject cameras_;
  QLabel* message_;
  double stamp_=0.;
  bool available_=false, busy_=false;
  QString pending_;
  int64_t request_id_=-1;
  unsigned generation_=0;
  std::chrono::steady_clock::time_point started_;
};
}
