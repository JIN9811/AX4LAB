#include "motor_controls.hpp"

#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QPushButton>
#include <QVBoxLayout>

namespace rebot_rviz_controls {
namespace {

bool freshStatus(double stamp) {
  const auto now = std::chrono::system_clock::now().time_since_epoch();
  const double age = std::chrono::duration<double>(now).count() - stamp;
  return age >= 0.0 && age < 2.0;
}

}  // namespace

MotorControls::MotorControls(const rclcpp::Node::SharedPtr& node, QWidget* parent)
: QGroupBox(tr("Motor controls · both arms"), parent) {
  auto* layout = new QVBoxLayout(this);
  auto* buttons = new QHBoxLayout;
  torque_on_ = new QPushButton(tr("Torque ON"), this);
  torque_on_->setObjectName("motor_torque_on");
  torque_on_->setToolTip(tr("Enable both arms in measured-position HOLD, then rearm planning."));
  torque_off_ = new QPushButton(tr("Torque OFF"), this);
  torque_off_->setObjectName("motor_torque_off");
  torque_off_->setToolTip(tr("Release torque on both arms. The arms can drop without support."));
  reset_ = new QPushButton(tr("Error Reset"), this);
  reset_->setObjectName("motor_error_reset");
  reset_->setToolTip(tr("Clear motor errors on both arms after the controller verifies torque is off."));
  buttons->addWidget(torque_on_);
  buttons->addWidget(torque_off_);
  buttons->addWidget(reset_);
  layout->addLayout(buttons);

  status_ = new QLabel(this);
  status_->setObjectName("motor_status");
  status_->setTextFormat(Qt::PlainText);
  status_->setWordWrap(true);
  layout->addWidget(status_);
  request_status_ = new QLabel(this);
  request_status_->setObjectName("motor_request_status");
  request_status_->setTextFormat(Qt::PlainText);
  request_status_->setWordWrap(true);
  layout->addWidget(request_status_);

  torque_client_ = node->create_client<SetBool>("/hardware/torque/both");
  reset_client_ = node->create_client<Trigger>("/hardware/reset_errors/both");
  rearm_client_ = node->create_client<Trigger>("/planning/rearm");
  operator_rearm_client_ = node->create_client<Trigger>("/planning/operator_rearm");
  subscription_ = node->create_subscription<std_msgs::msg::String>(
    "/hardware/output_status", rclcpp::SensorDataQoS().keep_last(1),
    [this](std_msgs::msg::String::ConstSharedPtr message) { acceptStatus(*message); });

  connect(torque_on_, &QPushButton::clicked, this, [this] { request(Request::TorqueOn, *torque_on_); });
  connect(torque_off_, &QPushButton::clicked, this, [this] { request(Request::TorqueOff, *torque_off_); });
  connect(reset_, &QPushButton::clicked, this, [this] { request(Request::Reset, *reset_); });
  refresh();
}

void MotorControls::acceptStatus(const std_msgs::msg::String& message) {
  const auto state = QJsonDocument::fromJson(QByteArray::fromStdString(message.data)).object();
  if (!state["timestamp"].isDouble() || !state["enabled"].isBool() || !state["released_sides"].isArray() ||
      !state["fault"].isString() || !state["hold_requested"].isBool()) {
    return;
  }
  const double stamp = state["timestamp"].toDouble();
  if (!freshStatus(stamp) || stamp < status_stamp_) return;
  const auto released = state["released_sides"].toArray();
  for (const auto& side : released) {
    if (side != QJsonValue("left") && side != QJsonValue("right")) return;
  }
  status_stamp_ = stamp;
  torque_enabled_ = state["enabled"].toBool();
  arm_released_ = !released.isEmpty();
  holding_ = state["hold_requested"].toBool() || state["vr_mode"].toString() == "HOLD";
  const bool had_fault = !fault_.isEmpty();
  fault_ = state["fault"].toString();
  if (had_fault != !fault_.isEmpty()) {
    status_->setStyleSheet(fault_.isEmpty() ? QString() :
      "QLabel { color: #861d1c; background-color: #fde8e7; font-weight: bold; }");
    reset_->setStyleSheet(fault_.isEmpty() ? QString() :
      "QPushButton { color: white; background-color: #b3261e; border: 1px solid #7c1b15; padding: 3px 6px; }"
      "QPushButton:disabled { color: #ffdad6; background-color: #6d2624; }");
  }
}

void MotorControls::refresh() {
  if (pending_ != Request::None && std::chrono::steady_clock::now() - request_started_ >
      std::chrono::seconds(20)) {
    forget_request_();
    forget_request_ = {};
    request_message_ = pending_ == Request::Rearm
      ? tr("Torque ON was acknowledged. Planning rearm timed out. Check status before retrying.")
      : tr("Motor request timed out. Check status before retrying.");
    pending_ = Request::None;
  }

  const bool fresh = freshStatus(status_stamp_);
  const bool available = fresh && pending_ == Request::None;
  const bool torque_service = available && torque_client_->service_is_ready();
  torque_on_->setEnabled(torque_service && rearmClient() && fault_.isEmpty() &&
    (!torque_enabled_ || arm_released_ || holding_));
  torque_off_->setEnabled(torque_service);
  reset_->setEnabled(available && !torque_enabled_ && reset_client_->service_is_ready());

  QString state = tr("Motor status unavailable");
  if (fresh) {
    if (!torque_enabled_) state = tr("Torque OFF");
    else if (arm_released_) state = tr("Torque partly released");
    else if (holding_) state = tr("Torque ON (HOLD)");
    else state = tr("Torque ON");
  }
  if (!fault_.isEmpty()) state += tr("\nMotor error · %1").arg(fault_);
  status_->setText(state);
  request_status_->setText(request_message_);
  request_status_->setVisible(!request_message_.isEmpty());
}

rclcpp::Client<MotorControls::Trigger>::SharedPtr MotorControls::rearmClient() const {
  if (operator_rearm_client_->service_is_ready()) return operator_rearm_client_;
  return rearm_client_->service_is_ready() ? rearm_client_ : nullptr;
}

void MotorControls::request(Request action, const QPushButton& button) {
  refresh();
  if (button.isEnabled()) send(action);
}

void MotorControls::send(Request action) {
  pending_ = action;
  request_started_ = std::chrono::steady_clock::now();
  try {
    if (action == Request::TorqueOn || action == Request::TorqueOff) {
      auto request = std::make_shared<SetBool::Request>();
      request->data = action == Request::TorqueOn;
      request_message_ = request->data ? tr("Enabling torque…") : tr("Releasing torque…");
      sendService<SetBool>(torque_client_, request);
    } else {
      const bool resetting = action == Request::Reset;
      request_message_ = resetting ? tr("Resetting motor errors…") : tr("Torque ON in HOLD. Rearming planning…");
      const auto client = resetting ? reset_client_ : rearmClient();
      if (client) sendService<Trigger>(client, std::make_shared<Trigger::Request>());
      else finish(false, tr("Planning rearm service unavailable."));
    }
  } catch (const std::exception& error) {
    finish(false, QString::fromUtf8(error.what()));
  }
  refresh();
}

template<typename Service>
void MotorControls::sendService(const typename rclcpp::Client<Service>::SharedPtr& client,
                                const typename Service::Request::SharedPtr& request) {
  const auto sent = client->async_send_request(request, [this](typename rclcpp::Client<Service>::SharedFuture future) {
    try {
      const auto response = future.get();
      finish(response->success, QString::fromStdString(response->message));
    } catch (const std::exception& error) {
      finish(false, QString::fromUtf8(error.what()));
    }
  });
  forget_request_ = [client, id = sent.request_id] { client->remove_pending_request(id); };
}

void MotorControls::finish(bool success, const QString& message) {
  const auto action = pending_;
  pending_ = Request::None;
  forget_request_ = {};
  if (success && action == Request::TorqueOn) {
    if (rearmClient()) {
      send(Request::Rearm);
      return;
    }
    request_message_ = tr("Torque ON in HOLD. Planning rearm service unavailable.");
  } else if (!success) {
    request_message_ = action == Request::Rearm
      ? tr("Torque ON in HOLD. Planning rearm failed.")
      : tr("Motor command failed.");
    if (!message.isEmpty()) request_message_ += " " + message;
  } else {
    request_message_ = message;
  }
  refresh();
}

}  // namespace rebot_rviz_controls
