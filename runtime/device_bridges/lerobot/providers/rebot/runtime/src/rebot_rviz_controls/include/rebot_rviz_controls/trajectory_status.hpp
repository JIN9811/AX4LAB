#pragma once
#include "rebot_rviz_controls/teaching_status.hpp"

namespace rebot_rviz_controls {
struct TrajectoryStatus {
  QJsonObject state;
  std::chrono::steady_clock::time_point received{};
  bool valid=false;
  void update(const std::string& json){
    const auto next=QJsonDocument::fromJson(QByteArray::fromStdString(json)).object();
    const double stamp=next["timestamp"].toDouble(),revision=next["revision"].toDouble();
    bool accepted=next["recording"].isBool() && next["id"].isString() && next["name"].isString() && next["arm"].isString() &&
      next["message"].isString() && next["outcome"].isString() && next["instance_id"].isString() && !next["instance_id"].toString().isEmpty() &&
      next["timestamp"].isDouble() && std::isfinite(stamp) && next["revision"].isDouble() && std::isfinite(revision) && revision>=0. && std::floor(revision)==revision &&
      next["samples"].isDouble() && next["samples"].toDouble()>=0. && next["duration_s"].isDouble() &&
      std::isfinite(next["duration_s"].toDouble()) && next["duration_s"].toDouble()>=0.;
    if(next["recording"].toBool())accepted=accepted && !next["id"].toString().isEmpty() && !teachingSides(next["arm"].toString()).empty();
    if(!accepted){valid=false;return;}
    if(!state.empty()){
      const bool same_instance=next["instance_id"]==state["instance_id"];
      // DDS transient history or late messages must not undo a confirmed result
      // or revive a recorder from before its restart. Ignored messages do not
      // refresh the receipt clock. Wall-clock reversal stays unavailable.
      if(stamp<state["timestamp"].toDouble() ||
         (same_instance && revision<state["revision"].toDouble()) ||
         (stamp==state["timestamp"].toDouble() && (!same_instance || revision==state["revision"].toDouble())))return;
    }
    state=next;received=std::chrono::steady_clock::now();valid=true;
  }

  bool fresh() const {
    const auto age=teachingWallTime()-state["timestamp"].toDouble();
    return valid && std::isfinite(age) && age>=0. && age<2. && std::chrono::steady_clock::now()-received<std::chrono::seconds(2);
  }
  bool recording() const{return state["recording"].toBool();}
};
}
