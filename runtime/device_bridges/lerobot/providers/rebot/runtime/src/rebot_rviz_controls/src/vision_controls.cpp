#include "vision_controls.hpp"
#include <QDateTime>
#include <QGridLayout>
#include <QJsonDocument>
#include <QLabel>
#include <QPushButton>
#include <rcl_interfaces/msg/parameter_type.hpp>
#include <cmath>

namespace rebot_rviz_controls {
VisionControls::VisionControls(const rclcpp::Node::SharedPtr& node,QWidget* parent):QWidget(parent) {
  auto* layout=new QGridLayout(this);layout->setContentsMargins(0,0,0,0);
  int y=0;
  for(const auto& entry:std::map<QString,QString>{{"d555","Overhead D555"},{"d405_left","Left D405"},{"d405_right","Right D405"}}) {
    const auto id=entry.first;
    auto* name=new QLabel(entry.second,this);
    auto* state=new QLabel("Status unavailable",this);
    state->setObjectName("camera_"+id+"_status");state->setWordWrap(true);state->setTextFormat(Qt::PlainText);
    auto* on=new QPushButton("Connect",this);on->setObjectName("camera_"+id+"_connect");
    auto* off=new QPushButton("Disconnect",this);off->setObjectName("camera_"+id+"_disconnect");
    on->setToolTip("Keep this camera connected between tasks; reconnect after an error.");
    off->setToolTip("Stop receiving and release this camera connection.");
    on->setEnabled(false);off->setEnabled(false);
    layout->addWidget(name,y,0);layout->addWidget(on,y,1);layout->addWidget(off,y,2);
    layout->addWidget(state,y+1,0,1,3);y+=2;
    rows_[id]={state,on,off};
    connect(on,&QPushButton::clicked,this,[this,id]{configure(id,"connected");});
    connect(off,&QPushButton::clicked,this,[this,id]{configure(id,"disabled");});
  }
  message_=new QLabel(this);message_->setObjectName("vision_request_status");
  message_->setWordWrap(true);message_->setTextFormat(Qt::PlainText);layout->addWidget(message_,y,0,1,3);
  client_=node->create_client<Config>("/grasp_search/cameras/config");
  subscription_=node->create_subscription<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local(),
    [this](std_msgs::msg::String::ConstSharedPtr msg){
      const auto state=QJsonDocument::fromJson(QByteArray::fromStdString(msg->data)).object();
      const auto camera=state["camera_status"].toObject();
      available_=camera["available"].toBool()&&camera["cameras"].isObject()&&state["busy"].isBool();
      stamp_=camera["timestamp"].toDouble();cameras_=camera["cameras"].toObject();
      busy_=state["busy"].toBool()||state["recovery_required"].toBool();
    });
}
void VisionControls::refresh() {
  if(!pending_.isEmpty()&&std::chrono::steady_clock::now()-started_>std::chrono::seconds(12)) {
    client_->remove_pending_request(request_id_);++generation_;pending_.clear();
    message_->setText("Camera request timed out. Live state below confirms the current connection.");
  }
  const double now=QDateTime::currentMSecsSinceEpoch()/1000.;
  const double age=now-stamp_;
  const bool fresh=available_&&std::isfinite(age)&&age>=0.&&age<3.;
  const bool blocked=!fresh||!client_->service_is_ready()||busy_||!pending_.isEmpty();
  for(const auto& [id,row]:rows_) {
    const auto camera=cameras_[id].toObject();
    const auto mode=camera["mode"].toString();
    const auto state=camera["state"].toString();
    QString text="Status unavailable",color="#c46c67";
    if(fresh) {
      if(pending_==id){text="Applying…";color="#c99837";}
      else if(state=="streaming") {text=camera["in_use"].toBool()?"Receiving · in use":"Receiving";color="#48a877";}
      else if(state=="connecting") {text="Connecting…";color="#c99837";}
      else if(state=="disabled") {text="Disconnected";color="#8b929e";}
      else if(state=="standby") {text="Standby · connect on demand";color="#8b929e";}
      else if(state=="error")text="Error: "+camera["error"].toString();
      if(state!="disabled"&&camera["last_frame_at"].isDouble())
        text+=QString(" · %1s ago").arg(std::max(0.,now-camera["last_frame_at"].toDouble()),0,'f',1);
    }
    row.state->setText(text);row.state->setStyleSheet("color:"+color);
    row.state->setToolTip(camera["error"].toString());
    row.connect->setEnabled(!blocked&&state!="connecting"&&!(mode=="connected"&&state=="streaming"));
    row.disconnect->setEnabled(!blocked&&mode!="disabled");
  }
}
void VisionControls::configure(const QString& camera,const QString& mode) {
  refresh();const auto& row=rows_.at(camera);
  if(!(mode=="connected"?row.connect:row.disconnect)->isEnabled())return;
  auto req=std::make_shared<Config::Request>();
  for(const auto& item:std::map<std::string,std::string>{{"camera",camera.toStdString()},{"mode",mode.toStdString()}}) {
    rcl_interfaces::msg::Parameter p;p.name=item.first;
    p.value.type=rcl_interfaces::msg::ParameterType::PARAMETER_STRING;p.value.string_value=item.second;req->parameters.push_back(p);
  }
  pending_=camera;started_=std::chrono::steady_clock::now();message_->clear();const auto generation=++generation_;
  refresh();
  try {
    auto sent=client_->async_send_request(req,[this,generation](rclcpp::Client<Config>::SharedFuture future){
      if(generation!=generation_)return;
      pending_.clear();
      try {
        const auto result=future.get()->result;
        message_->setText(result.successful?"Connection setting applied.":QString::fromStdString(result.reason));
      }catch(const std::exception& e){message_->setText(QString::fromUtf8(e.what()));}
      refresh();
    });request_id_=sent.request_id;
  }catch(const std::exception& e){pending_.clear();message_->setText(QString::fromUtf8(e.what()));refresh();}
}
}
