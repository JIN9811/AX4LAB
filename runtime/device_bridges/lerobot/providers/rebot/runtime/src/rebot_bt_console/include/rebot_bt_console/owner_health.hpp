#pragma once
#include <nlohmann/json.hpp>
#include <cmath>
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
// A missing gravity sample invalidates execution immediately. While the
// camera is back at HOME, a planner can still finish its CPU-only work.
inline bool waiting_at_home(const nlohmann::json& o) {
  try {
    if (owner_health_detail(o) != "gravity feedback not ready" ||
        !o.at("feedback_errors").empty() || !o.at("released_sides").empty() ||
        !o.at("gravity_rearm").empty() || !o.at("off_unconfirmed").empty() ||
        o.value("local_trajectory",false) || o.value("teaching_rearm",false)) return false;
    constexpr double home_limit = 0.017453292519943295;
    for (const auto* arm : {"left","right"}) {
      if (o.at("tracking").at(arm).get<bool>() ||
          o.at("teaching").at(arm).at("phase") != "HOLD") return false;
      for (size_t i=0; i<6; ++i) {
        const auto q=o.at("raw").at(arm).at(i).get<double>();
        const auto t=o.at("last_submitted_arm_rad").at(arm).at(i).get<double>();
        if (!std::isfinite(q) || !std::isfinite(t) || std::abs(q)>home_limit ||
            std::abs(t)>home_limit || std::abs(t-q)>home_limit ||
            o.at("commanded_velocity").at(arm).at(i).get<double>() != 0.) return false;
      }
    }
    return true;
  } catch(const std::exception&) { return false; }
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
