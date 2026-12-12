#pragma once
#include <moveit/robot_state/robot_state.hpp>
#include <QJsonArray>
#include <QJsonObject>
#include <QStringList>
#include <cmath>
#include <algorithm>
#include <map>
namespace rebot_rviz_controls {
// Observe verified home completions from the button, context menu or CLI.
// The first status is a baseline: retained startup state never erases an edit.
class HomeGoalSync {
public:
  QStringList consume(const QJsonObject& status,double now) {
    QStringList changed;
    const double stamp=status["timestamp"].toDouble(-1.);
    if(!std::isfinite(stamp) || now<stamp || now-stamp>=2.)return changed;
    if(!initialized_){initialized_=true;last_completion_=stamp;return changed;}
    const auto done=status["home_completion"].toObject();
    const double started=done["started_at"].toDouble(-1.);
    const double at=done["completed_at"].toDouble(-1.);
    const auto sides=done["sides"].toArray();
    if(!std::isfinite(at) || !std::isfinite(started) || started<=0. || started>at ||
       at<=last_completion_ || at>stamp || sides.empty())return changed;
    for(const auto& side:sides)
      if(!side.isString() || (side.toString()!="left" && side.toString()!="right"))return changed;
    if(started!=operation_started_){operation_started_=started;applied_.clear();}
    for(const auto& side:sides)if(!applied_.contains(side.toString())) {
      changed.push_back(side.toString());applied_.push_back(side.toString());
    }
    last_completion_=at;
    return changed;
  }
private:
  QStringList applied_;
  double last_completion_=0.,operation_started_=0.;
  bool initialized_=false;
};
inline bool resetHomeGoal(moveit::core::RobotState& goal,const QStringList& sides) {
  auto updated=goal;
  for(const auto& side:sides) {
    if(side!="left" && side!="right")return false;
    const auto* group=goal.getJointModelGroup(side.toStdString()+"_arm");
    if(!group || !updated.setToDefaultValues(group,"home"))return false;
  }
  updated.update();goal=updated;return true;
}
inline bool followMeasuredGoal(moveit::core::RobotState& goal,const QString& side,
                               const std::map<std::string,double>& measured) {
  if(side!="left" && side!="right")return false;
  auto updated=goal;
  bool changed=false;
  const auto prefix=side.toStdString();
  for(const bool finger:{false,true}) {
    for(int index=1;index<=(finger?2:6);++index) {
      const std::string joint=prefix+(finger?"_gripper_joint":"_joint")+std::to_string(index);
      const auto measured_joint=measured.find(joint);
      if(measured_joint==measured.end() || !std::isfinite(measured_joint->second) ||
         !goal.getRobotModel()->hasJointModel(joint))return false;
      const auto& bounds=goal.getRobotModel()->getVariableBounds(joint);
      const double position=std::clamp(measured_joint->second,bounds.min_position_,bounds.max_position_);
      if(std::abs(goal.getVariablePosition(joint)-position)>(finger?.00005:.001)) {
        updated.setVariablePosition(joint,position);
        changed=true;
      }
    }
  }
  if(changed) {updated.update();goal=updated;}
  return changed;
}
}
