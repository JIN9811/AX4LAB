#include "rebot_rviz_controls/teaching_panel.hpp"
#include <pluginlib/class_list_macros.hpp>
#include <QVBoxLayout>
#include <QGridLayout>
#include <QScrollArea>
#include <atomic>
#include <set>
namespace rebot_rviz_controls {
TeachingPanel::TeachingPanel(QWidget* parent):rviz_common::Panel(parent) {
  auto* outer=new QVBoxLayout(this);outer->setContentsMargins(0,0,0,0);
  auto* scroll=new QScrollArea(this);scroll->setWidgetResizable(true);scroll->setFrameShape(QFrame::NoFrame);
  auto* content=new QWidget(scroll);auto* layout=new QVBoxLayout(content);
  scroll->setWidget(content);outer->addWidget(scroll);
  arm_=new QComboBox(this);arm_->setObjectName("teaching_arm");
  arm_->addItem("Both arms","both");arm_->addItem("Left arm","left");arm_->addItem("Right arm","right");
  start_=new QPushButton("Start teaching",this);start_->setObjectName("teaching_start");
  name_=new QLineEdit(this);name_->setObjectName("teaching_name");name_->setPlaceholderText("Pose name (blank = next number)");name_->setMaxLength(80);
  name_->setToolTip("Leave blank to save poses as pose_001, pose_002, ... . Enter a name to use it instead. Recording requires a name.");
  save_=new QPushButton("Save current pose",this);save_->setObjectName("teaching_save");
  save_->setToolTip("Save one fresh measured snapshot of both arms and grippers to MoveIt Stored States. The arm choice controls teaching and is recorded with the snapshot. Existing names are never replaced.");
  end_=new QPushButton("End teaching → Hold here",this);end_->setObjectName("teaching_end");
  status_=new QLabel("Waiting for hardware status…",this);status_->setObjectName("teaching_status");status_->setWordWrap(true);
  auto* help=new QLabel("Start → guide by hand → stop and support until LOCKED → save → end. LOCKING is still restoring support. Load saved poses from MotionPlanning Stored States.",this);help->setWordWrap(true);
  for(auto* widget:std::initializer_list<QWidget*>{arm_,start_,name_,save_,end_})layout->addWidget(widget);
  auto* recording=new QGridLayout();
  record_=new QPushButton("Record",this);record_->setObjectName("teaching_record");
  record_stop_=new QPushButton("Stop && save",this);record_stop_->setObjectName("teaching_record_stop");
  record_cancel_=new QPushButton("Cancel recording",this);record_cancel_->setObjectName("teaching_record_cancel");
  record_status_=new QLabel("Recorder unavailable",this);record_status_->setObjectName("teaching_record_status");record_status_->setWordWrap(true);
  record_->setToolTip("Record measured arm and gripper motion. Recording does not change teaching or motor control.");
  recording->addWidget(record_,0,0);recording->addWidget(record_stop_,0,1);recording->addWidget(record_cancel_,1,0,1,2);recording->addWidget(record_status_,2,0,1,2);layout->addLayout(recording);
  for(auto* button:{record_,record_stop_,record_cancel_})button->setEnabled(false);
  auto* fingers=new QGridLayout();int row=0;
  for(const std::string side:{"left","right"}) {
    auto& g=grippers_[side];const auto key=QString::fromStdString(side);
    fingers->addWidget(new QLabel(side=="left"?"Left gripper":"Right gripper",this),row,0);
    g.open=new QPushButton("Open",this);g.close=new QPushButton("Close",this);
    g.open->setObjectName("teaching_"+key+"_gripper_open");g.close->setObjectName("teaching_"+key+"_gripper_close");
    g.open->setEnabled(false);g.close->setEnabled(false);
    fingers->addWidget(g.open,row,1);fingers->addWidget(g.close,row++,2);
    g.result=new QLabel(this);g.result->setObjectName("teaching_"+key+"_gripper_status");g.result->setWordWrap(true);
    fingers->addWidget(g.result,row++,0,1,3);
    connect(g.open,&QPushButton::clicked,[this,side]{requestGripper(side,true);});
    connect(g.close,&QPushButton::clicked,[this,side]{requestGripper(side,false);});
  }
  layout->addLayout(fingers);layout->addWidget(status_);layout->addWidget(help);
  start_->setEnabled(false);save_->setEnabled(false);end_->setEnabled(false);
  static std::atomic<unsigned> instance{0};
  node_=rclcpp::Node::make_shared("rebot_teaching_panel_"+std::to_string(++instance),rclcpp::NodeOptions().use_global_arguments(false));
  executor_.add_node(node_);
  for(const auto& side:{"left","right","both"})clients_[side]=node_->create_client<Teach>(std::string("/hardware/teach/")+side);
  for(auto& [side,g]:grippers_)g.client=node_->create_client<Teach>("/hardware/teach_gripper/"+side);
  save_client_=node_->create_client<Save>("/teaching/save");
  trajectory_client_=node_->create_client<Save>("/teaching/trajectory");
  trajectory_sub_=node_->create_subscription<std_msgs::msg::String>("/teaching/trajectory/status",rclcpp::QoS(1).transient_local(),[this](std_msgs::msg::String::ConstSharedPtr msg){trajectory_.update(msg->data);});
  status_sub_=node_->create_subscription<std_msgs::msg::String>("/hardware/output_status",1,[this](std_msgs::msg::String::ConstSharedPtr msg){hardware_.update(msg->data);});
  measured_sub_=node_->create_subscription<sensor_msgs::msg::JointState>("/hardware/joint_states",rclcpp::SensorDataQoS(),[this](sensor_msgs::msg::JointState::ConstSharedPtr msg){
    measurement_received_=std::chrono::steady_clock::now();measurement_stamp_=rclcpp::Time(msg->header.stamp).seconds();
    std::set<std::string> names;measurement_valid_=msg->name.size()==msg->position.size();
    for(size_t i=0;i<msg->name.size() && i<msg->position.size();++i)
      measurement_valid_=names.insert(msg->name[i]).second && std::isfinite(msg->position[i]) && measurement_valid_;
    const bool valid=measurement_valid_;
    for(const auto& side:{"left","right"}) {
      bool complete=valid;
      for(int i=1;i<=6;++i)complete=names.count(std::string(side)+"_joint"+std::to_string(i)) && complete;
      for(int i=1;i<=2;++i)complete=names.count(std::string(side)+"_gripper_joint"+std::to_string(i)) && complete;
      measurement_sides_[side]=complete;measurement_valid_=measurement_valid_ && complete;
    }
  });
  connect(start_,&QPushButton::clicked,[this]{requestTeaching(true);});
  connect(end_,&QPushButton::clicked,[this]{requestTeaching(false);});
  connect(save_,&QPushButton::clicked,this,&TeachingPanel::savePose);
  connect(record_,&QPushButton::clicked,[this]{requestTrajectory("start");});
  connect(record_stop_,&QPushButton::clicked,[this]{requestTrajectory("stop");});
  connect(record_cancel_,&QPushButton::clicked,[this]{requestTrajectory("cancel");});
  connect(arm_,QOverload<int>::of(&QComboBox::currentIndexChanged),[this]{detail_.clear();refresh();});
  connect(name_,&QLineEdit::textChanged,[this]{refresh();});
  timer_=new QTimer(this);connect(timer_,&QTimer::timeout,[this]{executor_.spin_some();refresh();});timer_->start(50);
}
TeachingPanel::~TeachingPanel() {timer_->stop();executor_.remove_node(node_);}
void TeachingPanel::refresh() {
  if(pending_ && std::chrono::steady_clock::now()-request_started_>std::chrono::seconds(5)) {
    if(saving_)save_client_->remove_pending_request(request_id_);else pending_client_->remove_pending_request(request_id_);
    ++generation_;pending_=false;awaiting_=!saving_;
    detail_=saving_?"Save acknowledgement lost; inspect Stored States before retrying this name.":"Request acknowledgement lost; waiting for actual hardware phase.";
    saving_=false;
  }
  const bool fresh=hardware_.fresh();
  if(awaiting_ && fresh && hardware_.state["timestamp"].toDouble()>=request_stamp_) {
    if(hardware_.all(requested_arm_,request_start_?"ACTIVE":"HOLD")) {
      awaiting_=false;detail_.clear();
    } else if(!hardware_.reason(requested_arm_).isEmpty() && hardware_.all(requested_arm_,"HOLD")) {
      awaiting_=false;detail_.clear();
    }
  }
  const auto arm=arm_->currentData().toString();
  const bool service=clients_.at(arm.toStdString())->service_is_ready();
  const bool free=!pending_ && !awaiting_;
  const double age=node_->now().seconds()-measurement_stamp_;
  const bool measured=measurement_valid_ && std::isfinite(age) && age>=0. && age<.25 &&
    std::chrono::steady_clock::now()-measurement_received_<std::chrono::milliseconds(250);
  start_->setEnabled(free && fresh && measured && service && hardware_.healthy(arm) && hardware_.all(arm,"HOLD") && hardware_.state["gravity_ready"].toBool());
  // End remains available after an uncertain start if hardware confirms teaching.
  end_->setEnabled(!pending_ && fresh && service && hardware_.canEnd(arm));
  save_->setEnabled(free && fresh && measured && hardware_.healthy(arm) && hardware_.stable(arm) && (name_->text().isEmpty() || teachingNameValid(name_->text())) && save_client_->service_is_ready());
  arm_->setEnabled(free);name_->setEnabled(!pending_);
  bool moving=false;
  for(const auto& value:hardware_.state["tracking"].toObject())moving=moving || value.toBool();
  for(auto& [side,g]:grippers_) {
    if(g.pending && std::chrono::steady_clock::now()-g.started>std::chrono::seconds(5)) {
      g.client->remove_pending_request(g.request_id);++g.generation;g.pending=false;
      g.result->setText("Acknowledgement lost; check measured opening before retrying.");
    }
    const auto key=QString::fromStdString(side);
    const bool available=free && !g.pending && fresh && measured && !moving &&
      !hardware_.state["teaching_rearm"].toBool() && hardware_.healthy(key) && hardware_.stable(key) && g.client->service_is_ready();
    g.open->setEnabled(available);g.close->setEnabled(available);
  }
  // Guidance is derived from the current observation on every refresh. Never
  // retain an ACTIVE success message across an automatic fault/phase change.
  QString observed=fresh?hardware_.summary(arm):"Hardware status unavailable or stale";
  if(fresh) {
    if(!hardware_.healthy(arm)) {
      const auto fault=hardware_.state["fault"].toString();
      observed+=" — "+(fault.isEmpty()?QString("Selected arm unavailable, released or faulted"):fault);
    }
    const auto reason=hardware_.reason(arm);
    if(!reason.isEmpty())observed+=" — "+reason;
    if(!hardware_.state["gravity_ready"].toBool())observed+=" — gravity feedback unavailable";
    if(!measured)observed+=" — measured feedback unavailable or stale";
  }
  if(pending_)status_->setText(QString(saving_?"Saving measured pose…":"Waiting for request acknowledgement…")+"\n"+observed);
  else if(awaiting_)status_->setText((detail_.isEmpty()?"Accepted — waiting for actual hardware phase…":detail_)+"\n"+observed);
  else if(!detail_.isEmpty())status_->setText(detail_+"\n"+observed); // Preserve save results alongside current state.
  else if(fresh && measured && hardware_.healthy(arm) && hardware_.all(arm,"ACTIVE") &&
          hardware_.state["gravity_ready"].toBool() && hardware_.reason(arm).isEmpty())
    status_->setText(observed+"\nTeaching active — guide by hand, then stop and support until LOCKED before letting go. End teaching also returns to HOLD.");
  else status_->setText(observed);
  bool selected_measured=std::isfinite(age) && age>=0. && age<.25 && std::chrono::steady_clock::now()-measurement_received_<std::chrono::milliseconds(250);
  for(const auto& side:teachingSides(arm))selected_measured=selected_measured && measurement_sides_[side];
  refreshTrajectory(selected_measured);
}
void TeachingPanel::refreshTrajectory(bool measured) {
  const bool fresh=trajectory_.fresh();const auto& state=trajectory_.state;
  if(trajectory_awaiting_ && fresh) {
    const bool restarted=state["instance_id"].toString()!=trajectory_instance_;
    const bool changed=state["revision"].toInt()>trajectory_revision_;
    const bool matches=trajectory_action_=="start"?
      state["name"].toString()==trajectory_name_ && state["arm"].toString()==trajectory_arm_:
      trajectory_action_=="cancel" || state["id"].toString()==trajectory_id_;
    if(restarted || (changed && matches)) {
      if(trajectory_pending_)trajectory_client_->remove_pending_request(trajectory_request_id_);
      trajectory_pending_=false;trajectory_awaiting_=false;++trajectory_generation_;
      trajectory_detail_=restarted?"Recorder restarted; previous request outcome unavailable.":QString();
    }
  }
  if(trajectory_pending_ && std::chrono::steady_clock::now()-trajectory_started_>std::chrono::seconds(10)) {
    trajectory_client_->remove_pending_request(trajectory_request_id_);trajectory_pending_=false;++trajectory_generation_;
    trajectory_detail_="Recording acknowledgement lost; waiting for recorder status. Do not repeat the request.";
  }
  const bool service=trajectory_client_->service_is_ready();const bool active=fresh && trajectory_.recording();
  const bool free=!trajectory_pending_ && !trajectory_awaiting_;
  const auto arm=arm_->currentData().toString();
  record_->setEnabled(free && fresh && service && !active && !pending_ && measured && hardware_.fresh() && hardware_.healthy(arm) && teachingNameValid(name_->text()));
  record_stop_->setEnabled(free && active && service);
  record_cancel_->setEnabled(!trajectory_pending_ && fresh && service && (active || trajectory_awaiting_));
  if(active || !free){arm_->setEnabled(false);name_->setEnabled(false);}
  QString observed;
  if(!fresh)observed="Recorder status unavailable or stale; recording outcome unknown";
  else if(active)observed=QString("Recording %1 · %2 s · %3 samples").arg(state["name"].toString()).arg(state["duration_s"].toDouble(),0,'f',1).arg(state["samples"].toInt());
  else observed=state["message"].toString();
  if(!service)observed+="\nRecorder service unavailable";
  if(trajectory_pending_)observed="Waiting for recording acknowledgement…\n"+observed;
  else if(trajectory_awaiting_ && trajectory_detail_.isEmpty())observed="Accepted — waiting for recorder status…\n"+observed;
  if(!trajectory_detail_.isEmpty())observed=trajectory_detail_+"\n"+observed;
  record_status_->setText(observed);
}
void TeachingPanel::requestTrajectory(const QString& action) {
  refresh();const auto* button=action=="start"?record_:action=="stop"?record_stop_:record_cancel_;if(!button->isEnabled())return;
  trajectory_action_=action;trajectory_name_=name_->text();trajectory_arm_=arm_->currentData().toString();
  trajectory_id_=trajectory_.state["id"].toString();trajectory_instance_=trajectory_.state["instance_id"].toString();trajectory_revision_=trajectory_.state["revision"].toInt();
  trajectory_pending_=trajectory_awaiting_=true;trajectory_detail_.clear();trajectory_started_=std::chrono::steady_clock::now();
  const auto generation=++trajectory_generation_;auto request=std::make_shared<Save::Request>();
  request->parameters={rclcpp::Parameter("action",action.toStdString()).to_parameter_msg()};
  if(action=="start"){
    request->parameters.push_back(rclcpp::Parameter("name",trajectory_name_.toStdString()).to_parameter_msg());
    request->parameters.push_back(rclcpp::Parameter("arm",trajectory_arm_.toStdString()).to_parameter_msg());
  }
  try {
    auto sent=trajectory_client_->async_send_request(request,[this,generation](rclcpp::Client<Save>::SharedFuture future){
      if(generation!=trajectory_generation_)return;trajectory_pending_=false;
      try{const auto response=future.get();
        if(response->results.size()!=1)trajectory_detail_="Recording response invalid; waiting for recorder status.";
        else if(!response->results.front().successful){trajectory_awaiting_=false;trajectory_detail_="Rejected: "+QString::fromStdString(response->results.front().reason);}
      }catch(const std::exception& e){trajectory_detail_="Recording outcome uncertain: "+QString::fromUtf8(e.what());}
      refresh();
    });trajectory_request_id_=sent.request_id;
  }catch(const std::exception& e){trajectory_pending_=false;trajectory_detail_="Recording outcome uncertain: "+QString::fromUtf8(e.what());}
  refresh();
}
void TeachingPanel::requestTeaching(bool start) {
  refresh();if(!(start?start_:end_)->isEnabled())return;
  requested_arm_=arm_->currentData().toString();request_start_=start;request_stamp_=teachingWallTime();
  pending_=true;saving_=false;awaiting_=false;detail_.clear();request_started_=std::chrono::steady_clock::now();
  const auto generation=++generation_;
  try {
    pending_client_=clients_.at(requested_arm_.toStdString());auto request=std::make_shared<Teach::Request>();request->data=start;
    auto sent=pending_client_->async_send_request(request,[this,generation](rclcpp::Client<Teach>::SharedFuture future){
      if(generation!=generation_)return;
      pending_=false;
      try {const auto response=future.get();awaiting_=response->success;if(!response->success)detail_="Rejected: "+QString::fromStdString(response->message);}
      catch(const std::exception& e){awaiting_=true;detail_="Request outcome uncertain: "+QString::fromUtf8(e.what());}
      refresh();
    });request_id_=sent.request_id;
  } catch(const std::exception& e){pending_=false;detail_=QString::fromUtf8(e.what());}
  refresh();
}
void TeachingPanel::requestGripper(const std::string& side,bool opening) {
  refresh();auto& g=grippers_.at(side);if(!(opening?g.open:g.close)->isEnabled())return;
  g.pending=true;g.started=std::chrono::steady_clock::now();const auto generation=++g.generation;
  g.result->setText(opening?"Requesting open…":"Requesting close…");
  auto request=std::make_shared<Teach::Request>();request->data=opening;
  try {
    auto sent=g.client->async_send_request(request,[this,side,generation](rclcpp::Client<Teach>::SharedFuture future){
      auto& current=grippers_.at(side);if(generation!=current.generation)return;
      current.pending=false;
      try {const auto response=future.get();current.result->setText((response->success?"Accepted: ":"Rejected: ")+QString::fromStdString(response->message));}
      catch(const std::exception& e){current.result->setText("Outcome uncertain: "+QString::fromUtf8(e.what()));}
      refresh();
    });g.request_id=sent.request_id;
  } catch(const std::exception& e){g.pending=false;g.result->setText(QString::fromUtf8(e.what()));}
  refresh();
}
void TeachingPanel::savePose() {
  refresh();if(!save_->isEnabled())return;
  auto request=std::make_shared<Save::Request>();
  request->parameters={rclcpp::Parameter("state_name",name_->text().toStdString()).to_parameter_msg(),rclcpp::Parameter("arm",arm_->currentData().toString().toStdString()).to_parameter_msg()};
  pending_=true;saving_=true;detail_.clear();request_started_=std::chrono::steady_clock::now();const auto generation=++generation_;
  try {
    auto sent=save_client_->async_send_request(request,[this,generation](rclcpp::Client<Save>::SharedFuture future){
      if(generation!=generation_)return;
      pending_=false;saving_=false;
      try {const auto response=future.get();
        if(response->results.size()!=1)detail_="Save response invalid; inspect Stored States before retrying.";
        else detail_=(response->results[0].successful?"Saved: ":"Save failed: ")+QString::fromStdString(response->results[0].reason);
      }catch(const std::exception& e){detail_="Save outcome uncertain: "+QString::fromUtf8(e.what());}
      refresh();
    });request_id_=sent.request_id;
  }catch(const std::exception& e){pending_=false;saving_=false;detail_=QString::fromUtf8(e.what());}
  refresh();
}
}
PLUGINLIB_EXPORT_CLASS(rebot_rviz_controls::TeachingPanel,rviz_common::Panel)
