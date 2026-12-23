#pragma once
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonArray>
#include <QRegularExpression>
#include <QStringList>
#include <chrono>
#include <cmath>

namespace rebot_rviz_controls {
inline double teachingWallTime() {
  return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
}
inline QStringList teachingSides(const QString& arm) {
  if(arm=="both")return {"left","right"};
  if(arm=="left" || arm=="right")return {arm};
  return {};
}
inline bool teachingNameValid(const QString& name) {
  static const QRegularExpression pattern("^[\\p{L}\\p{N}_][\\p{L}\\p{N}_. -]{0,79}$");
  return name==name.trimmed() && pattern.match(name).hasMatch();
}
// Hardware status is authoritative for transitions. A service acknowledgement
// only says that the owner accepted the request.
struct TeachingStatus {
  QJsonObject state;
  std::chrono::steady_clock::time_point received{};
  bool valid=false;
  void update(const std::string& json) {
    state=QJsonDocument::fromJson(QByteArray::fromStdString(json)).object();
    received=std::chrono::steady_clock::now();
    valid=state["timestamp"].isDouble() && state["enabled"].isBool() && state.contains("fault") &&
          (state["fault"].isString() || state["fault"].isBool() || state["fault"].isNull()) &&
          state["released_sides"].isArray() && state["gravity_ready"].isBool() && state["teaching"].isObject();
    for(const auto& item:state["released_sides"].toArray())valid=valid && item.isString();
    for(const auto& side:{"left","right"}) {
      const auto item=state["teaching"].toObject()[side].toObject();
      valid=valid && item["reason"].isString() &&
        QStringList{"HOLD","ENTERING","ACTIVE","EXITING"}.contains(item["phase"].toString());
    }
  }
  bool fresh() const {
    const double age=teachingWallTime()-state["timestamp"].toDouble();
    return valid && std::isfinite(age) && age>=0. && age<2. &&
      std::chrono::steady_clock::now()-received<std::chrono::seconds(2);
  }
  bool healthy(const QString& arm) const {
    const auto sides=teachingSides(arm);
    if(sides.empty() || !state["enabled"].toBool() || state["fault"].toBool() || !state["fault"].toString().isEmpty())return false;
    for(const auto& side:sides)if(state["released_sides"].toArray().contains(side))return false;
    return true;
  }
  QString phase(const QString& side) const {return state["teaching"].toObject()[side].toObject()["phase"].toString();}
  bool all(const QString& arm,const QString& expected) const {
    const auto sides=teachingSides(arm);if(sides.empty())return false;
    for(const auto& side:sides)if(phase(side)!=expected)return false;
    return true;
  }
  bool stable(const QString& arm) const {
    const auto sides=teachingSides(arm);if(sides.empty())return false;
    for(const auto& side:sides)if(phase(side)!="HOLD" && phase(side)!="ACTIVE")return false;
    return true;
  }
  bool canEnd(const QString& arm) const {
    for(const auto& side:teachingSides(arm))if(phase(side)=="ENTERING" || phase(side)=="ACTIVE")return true;
    return false;
  }
  QString reason(const QString& arm) const {
    QStringList reasons;
    for(const auto& side:teachingSides(arm)) {
      const auto why=state["teaching"].toObject()[side].toObject()["reason"].toString();
      if(!why.isEmpty())reasons<<side+": "+why;
    }
    return reasons.join("; ");
  }
  QString summary(const QString& arm) const {
    QStringList phases;
    for(const auto& side:teachingSides(arm)) {
      auto label=phase(side);
      const auto item=state["teaching"].toObject()[side].toObject();
      if(label=="ACTIVE") {
        const auto motion=item["motion"].toString();
        if(motion=="FOLLOW")label+=" / FOLLOW";
        else if(motion=="LOCKED")label+=item["lock_ready"].toBool()?" / LOCKED":" / LOCKING";
      }
      phases<<side+": "+label;
    }
    return phases.join(" · ");
  }
};
}
