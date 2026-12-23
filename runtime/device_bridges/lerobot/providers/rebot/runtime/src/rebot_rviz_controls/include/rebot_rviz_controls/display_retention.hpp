#pragma once
#include <QJsonObject>
#include <QString>
namespace rebot_rviz_controls {
// Keep only one run ID. Plan-only previews remain available for inspection;
// a completed physical run no longer needs its rendered trajectory/scene.
class DisplayRetention {
public:
  bool busy() const { return !run_.isEmpty(); }
  bool consume(const QJsonObject& event) {
    if(event["event"].toString()!="run")return false;
    const auto id=event["run_id"].toString();
    if(id.isEmpty())return false;
    if(event["status"].toString()=="RUNNING") {run_=id;return false;}
    if(id!=run_)return false;
    const auto status=event["status"].toString();
    if(status=="SUCCESS" || status=="FAILURE" || status=="IDLE")run_.clear();
    return status=="SUCCESS" && event["message"].toString().startsWith("MTC task SUCCESS");
  }
private:
  QString run_;
};
}
