#pragma once
#include <nlohmann/json.hpp>
namespace rebot_bt {
inline bool owner_healthy(const nlohmann::json& o) {
  try {
    const auto& fault=o.at("fault");
    const bool clear=fault.is_null() || (fault.is_string() && fault.get<std::string>().empty()) || (fault.is_boolean() && !fault.get<bool>());
    return o.value("enabled",false) && clear && !o.value("hold_requested",false)
      && !(o.contains("recovery") && o.at("recovery").value("busy",false))
      && (!o.value("gravity_compensation",false) || o.value("gravity_ready",false));
  }catch(const std::exception&){return false;}
}
inline std::string owner_health_detail(const nlohmann::json& o) {
  if(owner_healthy(o))return {};
  try {
    const auto& fault=o.at("fault");
    if(fault.is_string() && !fault.get<std::string>().empty())return "motor fault: "+fault.get<std::string>();
    if(!o.value("enabled",false))return "torque disabled";
    if(o.value("hold_requested",false))return "owner hold requested";
    if(o.contains("recovery") && o.at("recovery").value("busy",false))return "motor recovery in progress";
    if(o.value("gravity_compensation",false) && !o.value("gravity_ready",false))return "gravity feedback not ready";
    return "motor fault or invalid owner status";
  }catch(const std::exception&){return "invalid owner status";}
}
inline bool owner_recoverable(const nlohmann::json& o) {
  try {
    const auto& fault=o.at("fault");
    const bool clear=fault.is_null() || (fault.is_string() && fault.get<std::string>().empty()) || (fault.is_boolean() && !fault.get<bool>());
    if(!clear || (o.contains("feedback_errors") && !o.at("feedback_errors").empty()) ||
       (o.contains("recovery") && o.at("recovery").value("busy",false)))return false;
    if(o.contains("tracking"))for(const auto& value:o.at("tracking"))if(value.get<bool>())return false;
    if(o.value("enabled",false))return owner_healthy(o);
    const auto& released=o.at("released_sides");
    return released.is_array() && released.size()==2 &&
      ((released[0]=="left" && released[1]=="right") || (released[0]=="right" && released[1]=="left"));
  }catch(const std::exception&){return false;}
}
}
