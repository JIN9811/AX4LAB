#include "rebot_rviz_controls/home_panel.hpp"
#include "motor_controls.hpp"
#include "vision_controls.hpp"
#include <QScrollArea>
#include <QToolButton>
#include "workcell_alignment.hpp"
#include <pluginlib/class_list_macros.hpp>
#include <QVBoxLayout>
#include <QJsonDocument>
#include <QJsonObject>
#include <QDateTime>
#include <QDesktopServices>
#include <QLocalSocket>
#include <QMessageBox>
#include <QSignalBlocker>
#include <QUrl>
#include <QElapsedTimer>
#include <malloc.h>
#include <atomic>
#include <cmath>
#include <rviz_common/display_context.hpp>
#include <rviz_common/display_group.hpp>
#include <moveit/motion_planning_rviz_plugin/motion_planning_display.hpp>
namespace rebot_rviz_controls {
HomePanel::HomePanel(QWidget* parent):rviz_common::Panel(parent) {
  auto outer=new QVBoxLayout(this);outer->setContentsMargins(0,0,0,0);
  auto scroll=new QScrollArea(this);scroll->setObjectName("robot_controls_scroll");
  scroll->setWidgetResizable(true);scroll->setFrameShape(QFrame::NoFrame);
  auto content=new QWidget(scroll);auto layout=new QVBoxLayout(content);scroll->setWidget(content);outer->addWidget(scroll);
  // Sections change presentation only: hiding a section keeps its live state and clients running.
  const auto section=[&](const QString& id,const QString& title,QWidget* body){
    auto container=new QWidget(content);auto column=new QVBoxLayout(container);column->setContentsMargins(0,0,0,0);
    auto toggle=new QToolButton(container);toggle->setObjectName(id+"_section_toggle");
    toggle->setText(title);toggle->setCheckable(true);toggle->setChecked(true);
    toggle->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);toggle->setArrowType(Qt::DownArrow);
    toggle->setSizePolicy(QSizePolicy::Expanding,QSizePolicy::Fixed);
    column->addWidget(toggle);column->addWidget(body);
    connect(toggle,&QToolButton::toggled,body,[toggle,body](bool open){
      body->setVisible(open);toggle->setArrowType(open?Qt::DownArrow:Qt::RightArrow);
    });
    layout->addWidget(container);
  };
  auto mtc_editor=new QPushButton(tr("Open MTC Editor"),this);
  mtc_editor->setObjectName("open_mtc_editor");
  mtc_editor->setToolTip(tr("Open the AX4LAB Motion workspace."));
  layout->addWidget(mtc_editor);
  connect(mtc_editor,&QPushButton::clicked,this,[this]{
    QLocalSocket browser;
    browser.connectToServer(qEnvironmentVariable("REBOT_MTC_BROWSER_SOCKET","/workspace/.runtime/mtc-browser.sock"));
    if(browser.waitForConnected(100))return;
    const QUrl url("http://127.0.0.1:7861/manipulation/tasks/");
    if(!QDesktopServices::openUrl(url)) {
      QMessageBox::information(this,tr("Open MTC Editor"),
        tr("Open this address in the desktop browser:\n%1").arg(url.toString()));
    }
  });
  arm_=new QComboBox(this);arm_->setObjectName("home_arm");
  arm_->addItem("Both arms","both");arm_->addItem("Left arm","left");arm_->addItem("Right arm","right");
  home_=new QPushButton("Go Home",this);home_->setObjectName("go_home_button");home_->setEnabled(false);
  home_->setToolTip("Return selected arm joints to home through MoveIt. Gripper and torque stay unchanged.");
  status_=new QLabel("Waiting for planning worker…",this);status_->setObjectName("home_status");status_->setWordWrap(true);
  auto home_body=new QWidget(content);auto home_layout=new QVBoxLayout(home_body);home_layout->setContentsMargins(0,0,0,0);
  home_layout->addWidget(arm_);home_layout->addWidget(home_);home_layout->addWidget(status_);
  section("home","Home movement",home_body);
  recovery_enabled_=new QCheckBox("Automatic recovery",this);recovery_enabled_->setObjectName("recovery_enabled");
  recovery_enabled_->setEnabled(false);
  recovery_enabled_->setToolTip("Persist automatic recovery for future faults. Enabling does not recover an existing fault.");
  recover_home_=new QPushButton("Recover & Home",this);recover_home_->setObjectName("recover_home_button");recover_home_->setEnabled(false);
  recover_home_->setToolTip("Recover the current eligible fault, then return home through the existing checked planning route.");
  recovery_cancel_=new QPushButton("Cancel recovery",this);recovery_cancel_->setObjectName("recovery_cancel_button");recovery_cancel_->setEnabled(false);
  recovery_status_=new QLabel("Recovery unavailable or status stale",this);recovery_status_->setObjectName("recovery_status");recovery_status_->setWordWrap(true);
  auto recovery_body=new QWidget(content);auto recovery_layout=new QVBoxLayout(recovery_body);recovery_layout->setContentsMargins(0,0,0,0);
  recovery_layout->addWidget(recovery_enabled_);recovery_layout->addWidget(recover_home_);
  recovery_layout->addWidget(recovery_cancel_);recovery_layout->addWidget(recovery_status_);
  static std::atomic<unsigned> instance{0};
  node_=rclcpp::Node::make_shared("rebot_home_panel_"+std::to_string(++instance), rclcpp::NodeOptions().use_global_arguments(false));
  executor_.add_node(node_);
  motor_controls_ = new MotorControls(node_, this);
  motor_controls_->setTitle(QString());motor_controls_->setFlat(true);
  section("motor","Motors / torque · both arms",motor_controls_);
  section("recovery","Error recovery",recovery_body);
  vision_controls_=new VisionControls(node_,content);section("vision","Vision · D405 / D555",vision_controls_);
  auto alignment=new WorkcellAlignment(content);alignment->setTitle(QString());alignment->setFlat(true);
  section("alignment","Workcell alignment",alignment);
  layout->addStretch();
  for(const auto& side:{"left","right","both"})
    clients_[side]=node_->create_client<Trigger>(std::string("/grasp_search/home_")+side);
  recovery_config_client_=node_->create_client<SetBool>("/planning/recovery/config");
  recovery_start_client_=node_->create_client<Trigger>("/planning/recovery/start");
  recovery_cancel_client_=node_->create_client<Trigger>("/planning/recovery/cancel");
  recovery_status_client_=node_->create_client<Trigger>("/planning/recovery/status");
  recovery_subscription_=node_->create_subscription<std_msgs::msg::String>("/planning/recovery/status",rclcpp::QoS(1).transient_local(),
    [this](std_msgs::msg::String::ConstSharedPtr msg){
      acceptRecoveryStatus(QJsonDocument::fromJson(QByteArray::fromStdString(msg->data)).object());
    });
  subscription_=node_->create_subscription<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local(),
    [this](std_msgs::msg::String::ConstSharedPtr msg){
      const auto state=QJsonDocument::fromJson(QByteArray::fromStdString(msg->data)).object();
      if(!state["busy"].isBool() || !state["timestamp"].isDouble() || !state["recovery_required"].isBool()) {
        stamp_=0.;return;
      }
      stamp_=state["timestamp"].toDouble();busy_=state["busy"].toBool();recovery_=state["recovery_required"].toBool();
      detail_=state["phase"].toString()+": "+state["detail"].toString();
      awaiting_status_=false;
      const auto sides=goal_sync_.consume(state,QDateTime::currentMSecsSinceEpoch()/1000.);
      const auto active=busy_ ? state["grasp_goal_side"].toString() : QString();
      if(!grasp_side_.isEmpty() && active.isEmpty())final_grasp_side_=grasp_side_;
      grasp_side_=active=="left" || active=="right" ? active : QString();
      if(!sides.empty()) {final_grasp_side_.clear();synchronizeGoal(sides);}
    });
  measured_subscription_=node_->create_subscription<sensor_msgs::msg::JointState>(
    "/hardware/joint_states",rclcpp::SensorDataQoS().keep_last(1),
    [this](sensor_msgs::msg::JointState::ConstSharedPtr msg) {
      if(msg->name.size()!=msg->position.size())return;
      measured_.clear();
      for(size_t i=0;i<msg->name.size();++i)measured_[msg->name[i]]=msg->position[i];
      measured_stamp_=msg->header.stamp.sec+msg->header.stamp.nanosec/1e9;
    });
  task_events_=node_->create_subscription<std_msgs::msg::String>("/bt_console/events",rclcpp::QoS(20),
    [this](std_msgs::msg::String::ConstSharedPtr msg) {
      if(display_retention_.consume(QJsonDocument::fromJson(QByteArray::fromStdString(msg->data)).object()))
        clearCompletedVisuals();
    });
  connect(home_,&QPushButton::clicked,this,&HomePanel::requestHome);
  connect(recovery_enabled_,&QCheckBox::clicked,this,&HomePanel::setRecoveryEnabled);
  connect(recover_home_,&QPushButton::clicked,[this]{requestRecovery(false);});
  connect(recovery_cancel_,&QPushButton::clicked,[this]{requestRecovery(true);});
  memory_timer_=new QTimer(this);memory_timer_->setObjectName("idle_memory_reclaim");
  memory_timer_->setSingleShot(true);memory_timer_->setInterval(10000);
  connect(memory_timer_,&QTimer::timeout,[this] {
    const double age=QDateTime::currentMSecsSinceEpoch()/1000.-stamp_;
    if(!std::isfinite(age) || age<0. || age>=2. || busy_ || display_retention_.busy()
        || pending_ || awaiting_status_ || recovery_busy_)return;
    memory_reclaim_pending_=false;
#ifdef __GLIBC__
    const auto unused=mallinfo2().fordblks;
    if(unused>=128u*1024u*1024u) {
      QElapsedTimer elapsed;elapsed.start();malloc_trim(0);
      RCLCPP_INFO(node_->get_logger(),"Idle RViz heap reclaim: free_mib=%.1f elapsed_ms=%lld; displays retained",
                  unused/1048576.,static_cast<long long>(elapsed.elapsed()));
    }
#endif
  });
  timer_=new QTimer(this);connect(timer_,&QTimer::timeout,[this]{executor_.spin_some();followMeasuredGrasp();refresh();});timer_->start(100);
}
HomePanel::~HomePanel() {
  timer_->stop();memory_timer_->stop();executor_.remove_node(node_);
}
void HomePanel::refresh() {
  motor_controls_->refresh();
  vision_controls_->refresh();
  refreshRecovery();
  if(pending_ && std::chrono::steady_clock::now()-request_started_>std::chrono::seconds(5)) {
    pending_client_->remove_pending_request(request_id_);
    ++request_generation_;pending_=false;awaiting_status_=true;
    request_error_="Request acknowledgement lost; outcome uncertain. Check execution status before retrying.";
  }
  const double age=QDateTime::currentMSecsSinceEpoch()/1000.-stamp_;
  const bool fresh=std::isfinite(age) && age>=0. && age<2.;
  if(!fresh || busy_ || display_retention_.busy() || pending_ || awaiting_status_ || recovery_busy_) {
    memory_timer_->stop();memory_reclaim_pending_=true;
  } else if(memory_reclaim_pending_ && !memory_timer_->isActive())memory_timer_->start();
  const bool available=clients_.at(arm_->currentData().toString().toStdString())->service_is_ready();
  const bool recovery_blocks_home=recovery_busy_ || recovery_uncertain_ ||
    recovery_request_==RecoveryRequest::Start || recovery_request_==RecoveryRequest::Cancel;
  home_->setEnabled(fresh && available && !busy_ && !recovery_ && !pending_ && !awaiting_status_ && !recovery_blocks_home);
  arm_->setEnabled(!pending_ && !awaiting_status_ && !busy_ && !recovery_blocks_home);
  if(pending_)status_->setText("Waiting for request acknowledgement…");
  else if(awaiting_status_)status_->setText("Accepted — waiting for execution status…");
  else if(!fresh || !available)status_->setText("Planning worker unavailable or status stale");
  else status_->setText(request_error_.isEmpty()?detail_:request_error_);
}
bool HomePanel::acceptRecoveryStatus(const QJsonObject& state) {
  if(!state["enabled"].isBool() || !state["available"].isBool() || !state["busy"].isBool() ||
     !state["phase"].isString() || !state["message"].isString() || !state["timestamp"].isDouble()) {
    recovery_known_=false;return false;
  }
  const double stamp=state["timestamp"].toDouble();
  const double age=QDateTime::currentMSecsSinceEpoch()/1000.-stamp;
  if(!std::isfinite(age) || age<0. || age>=2.)return false;
  // A delayed service reply must not overwrite a newer topic update.
  if(stamp>=recovery_stamp_) {
    recovery_stamp_=stamp;recovery_known_=true;
    recovery_enabled_confirmed_=state["enabled"].toBool();
    recovery_available_=state["available"].toBool();recovery_busy_=state["busy"].toBool();
    recovery_detail_=state["phase"].toString()+": "+state["message"].toString();
    recovery_status_->setToolTip("Incident: "+state["incident_id"].toString()+"\nAttempt: "+state["attempt_id"].toString());
  }
  return true;
}
void HomePanel::refreshRecovery() {
  const auto now=std::chrono::steady_clock::now();
  if(recovery_request_!=RecoveryRequest::None && now-recovery_started_>std::chrono::seconds(5)) {
    recovery_unconfirmed_request_=recovery_request_;
    removeRecoveryRequest();recovery_uncertain_=true;
    recovery_notice_="Request acknowledgement lost; checking confirmed recovery status.";
  }
  if(recovery_read_pending_ && now-recovery_read_started_>std::chrono::seconds(2)) {
    recovery_status_client_->remove_pending_request(recovery_read_id_);
    ++recovery_read_generation_;recovery_read_pending_=false;
    recovery_next_read_=now+std::chrono::seconds(1);
  }
  const double age=QDateTime::currentMSecsSinceEpoch()/1000.-recovery_stamp_;
  const bool fresh=recovery_known_ && std::isfinite(age) && age>=0. && age<2.;
  const bool connected=recovery_status_client_->service_is_ready();
  if(recovery_request_==RecoveryRequest::None && (!fresh || recovery_uncertain_))readRecoveryStatus();
  const bool waiting=recovery_request_!=RecoveryRequest::None || recovery_uncertain_;
  {const QSignalBlocker blocker(recovery_enabled_);recovery_enabled_->setChecked(recovery_enabled_confirmed_);}
  recovery_enabled_->setEnabled(fresh && connected && recovery_config_client_->service_is_ready() && !waiting);
  // The coordinator confirms eligibility and owns aborting any prior planning work.
  recover_home_->setEnabled(fresh && connected && recovery_available_ && !recovery_busy_ &&
    recovery_start_client_->service_is_ready() && !waiting);
  // Once busy is confirmed, cancellation remains available even if the start ACK was lost.
  recovery_cancel_->setEnabled(fresh && connected && recovery_busy_ && recovery_cancel_client_->service_is_ready() &&
    recovery_request_!=RecoveryRequest::Cancel &&
    !(recovery_uncertain_ && recovery_unconfirmed_request_==RecoveryRequest::Cancel));
  if(!fresh || !connected)recovery_status_->setText("Recovery unavailable or status stale");
  else if(recovery_request_!=RecoveryRequest::None) {
    recovery_status_->setText(recovery_request_==RecoveryRequest::Config?"Waiting for saved recovery setting…":
      recovery_request_==RecoveryRequest::Start?"Waiting for recovery acknowledgement…":"Waiting for cancellation acknowledgement…");
  } else if(recovery_uncertain_)recovery_status_->setText(recovery_notice_+" Waiting for confirmed status…");
  else recovery_status_->setText(QString("Automatic recovery: %1 — ").arg(recovery_enabled_confirmed_?"ON":"OFF")+
    recovery_detail_+(recovery_notice_.isEmpty()?QString():"\n"+recovery_notice_));
}
void HomePanel::readRecoveryStatus() {
  if(recovery_read_pending_ || std::chrono::steady_clock::now()<recovery_next_read_ ||
     !recovery_status_client_->service_is_ready())return;
  recovery_read_pending_=true;recovery_read_started_=std::chrono::steady_clock::now();
  recovery_next_read_=recovery_read_started_+std::chrono::seconds(1);
  const auto generation=++recovery_read_generation_;
  try {
    auto sent=recovery_status_client_->async_send_request(std::make_shared<Trigger::Request>(),
      [this,generation](rclcpp::Client<Trigger>::SharedFuture future){
        if(generation!=recovery_read_generation_)return;
        recovery_read_pending_=false;
        try {
          const auto result=future.get();
          const auto state=QJsonDocument::fromJson(QByteArray::fromStdString(result->message)).object();
          if(result->success && acceptRecoveryStatus(state) && state["timestamp"].toDouble()>=recovery_confirmation_after_)
            recovery_uncertain_=false;
        } catch(const std::exception&) { /* Keep controls gated until a confirmed read succeeds. */ }
        refresh();
      });
    recovery_read_id_=sent.request_id;
  } catch(const std::exception&) {recovery_read_pending_=false;}
}
void HomePanel::removeRecoveryRequest() {
  if(recovery_request_id_>=0) {
    if(recovery_request_==RecoveryRequest::Config)recovery_config_client_->remove_pending_request(recovery_request_id_);
    else if(recovery_request_==RecoveryRequest::Start)recovery_start_client_->remove_pending_request(recovery_request_id_);
    else if(recovery_request_==RecoveryRequest::Cancel)recovery_cancel_client_->remove_pending_request(recovery_request_id_);
  }
  ++recovery_generation_;recovery_request_=RecoveryRequest::None;recovery_request_id_=-1;
}
void HomePanel::beginRecoveryRequest(RecoveryRequest request) {
  removeRecoveryRequest();
  if(recovery_read_pending_)recovery_status_client_->remove_pending_request(recovery_read_id_);
  ++recovery_read_generation_;recovery_read_pending_=false;
  recovery_request_=request;recovery_started_=std::chrono::steady_clock::now();
  recovery_confirmation_after_=QDateTime::currentMSecsSinceEpoch()/1000.;
  recovery_uncertain_=false;recovery_notice_.clear();recovery_next_read_=recovery_started_;
  refresh();
}
void HomePanel::finishRecoveryRequest(unsigned generation,bool success,const QString& message) {
  if(generation!=recovery_generation_)return;
  recovery_unconfirmed_request_=recovery_request_;
  recovery_request_=RecoveryRequest::None;recovery_request_id_=-1;recovery_uncertain_=true;
  recovery_notice_=success?QString():"Rejected or unconfirmed: "+message;
  // Never retry a mutation. Only read back the coordinator's persisted/current state.
  readRecoveryStatus();refresh();
}
void HomePanel::setRecoveryEnabled(bool enabled) {
  refresh();if(!recovery_enabled_->isEnabled())return;
  beginRecoveryRequest(RecoveryRequest::Config);const auto generation=recovery_generation_;
  auto request=std::make_shared<SetBool::Request>();request->data=enabled;
  try {
    auto sent=recovery_config_client_->async_send_request(request,
      [this,generation](rclcpp::Client<SetBool>::SharedFuture future){
        try {const auto result=future.get();finishRecoveryRequest(generation,result->success,QString::fromStdString(result->message));}
        catch(const std::exception& e){finishRecoveryRequest(generation,false,QString::fromUtf8(e.what()));}
      });
    recovery_request_id_=sent.request_id;
  } catch(const std::exception& e){finishRecoveryRequest(generation,false,QString::fromUtf8(e.what()));}
}
void HomePanel::requestRecovery(bool cancel) {
  refresh();if(!(cancel?recovery_cancel_:recover_home_)->isEnabled())return;
  beginRecoveryRequest(cancel?RecoveryRequest::Cancel:RecoveryRequest::Start);
  const auto generation=recovery_generation_;const auto client=cancel?recovery_cancel_client_:recovery_start_client_;
  try {
    auto sent=client->async_send_request(std::make_shared<Trigger::Request>(),
      [this,generation](rclcpp::Client<Trigger>::SharedFuture future){
        try {const auto result=future.get();finishRecoveryRequest(generation,result->success,QString::fromStdString(result->message));}
        catch(const std::exception& e){finishRecoveryRequest(generation,false,QString::fromUtf8(e.what()));}
      });
    recovery_request_id_=sent.request_id;
  } catch(const std::exception& e){finishRecoveryRequest(generation,false,QString::fromUtf8(e.what()));}
}
void HomePanel::followMeasuredGrasp() {
  const double now=QDateTime::currentMSecsSinceEpoch()/1000.;
  if(now<stamp_ || now-stamp_>=2. || now<measured_stamp_ || now-measured_stamp_>=.35)return;
  const auto side=grasp_side_.isEmpty()?final_grasp_side_:grasp_side_;
  if(side.isEmpty())return;
  synchronizeGoal({side},&measured_);
  final_grasp_side_.clear();
}
void HomePanel::synchronizeGoal(const QStringList& sides, const std::map<std::string,double>* measured) {
  if(!getDisplayContext())return;
  // The external update_goal_state topics replace the whole query. Use MoveIt's
  // display API so the other arm and gripper goals remain exactly as edited.
  const auto visit=[&](auto&& self,rviz_common::DisplayGroup* group)->void {
    if(!group)return;
    for(int i=0;i<group->numDisplays();++i) {
      auto* display=group->getDisplayAt(i);
      if(auto* planning=qobject_cast<moveit_rviz_plugin::MotionPlanningDisplay*>(display)) {
        if(!planning->getQueryGoalStateHandler())continue;
        auto goal=*planning->getQueryGoalState();
        const bool updated=measured?followMeasuredGoal(goal,sides.front(),*measured):resetHomeGoal(goal,sides);
        if(updated)planning->setQueryGoalState(goal);
      }
      if(auto* child=qobject_cast<rviz_common::DisplayGroup*>(display))self(self,child);
    }
  };
  visit(visit,getDisplayContext()->getRootDisplayGroup());
}
void HomePanel::clearCompletedVisuals() {
  if(!getDisplayContext())return;
  const auto visit=[&](auto&& self,rviz_common::DisplayGroup* group)->void {
    if(!group)return;
    for(int i=0;i<group->numDisplays();++i) {
      auto* display=group->getDisplayAt(i);
      // Drop only the completed path; preserve planning goals, scene and panels.
      if(auto* planning=qobject_cast<moveit_rviz_plugin::MotionPlanningDisplay*>(display))
        planning->dropVisualizedTrajectory();
      else if(display->getClassId()=="moveit_task_constructor/Motion Planning Tasks" ||
              display->getName()=="Scale Virtual Replay")
        display->reset();
      if(auto* child=qobject_cast<rviz_common::DisplayGroup*>(display))self(self,child);
    }
  };
  visit(visit,getDisplayContext()->getRootDisplayGroup());
}
void HomePanel::requestHome() {
  refresh();if(!home_->isEnabled())return;
  pending_=true;request_started_=std::chrono::steady_clock::now();request_error_.clear();refresh();
  const auto generation=++request_generation_;
  try {
    pending_client_=clients_.at(arm_->currentData().toString().toStdString());
    auto sent=pending_client_->async_send_request(std::make_shared<Trigger::Request>(),
      [this,generation](rclcpp::Client<Trigger>::SharedFuture future){
        if(generation!=request_generation_)return;
        pending_=false;
        try {
          const auto result=future.get();awaiting_status_=result->success;
          if(!result->success){request_error_="Rejected: "+QString::fromStdString(result->message);}
        } catch(const std::exception& e) {request_error_=QString::fromUtf8(e.what());}
        refresh();
      });
    request_id_=sent.request_id;
  } catch(const std::exception& e) {pending_=false;request_error_=QString::fromUtf8(e.what());refresh();}
}
}
PLUGINLIB_EXPORT_CLASS(rebot_rviz_controls::HomePanel,rviz_common::Panel)
