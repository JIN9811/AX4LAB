#pragma once
#include <tinyxml2.h>
#include <algorithm>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace rebot_bt {
using PickupViews=std::map<std::string,std::string>;

enum class MotionPhase { None, ViewNotSent, PickupNotAccepted, EmptyHome, ReturnUnverified,
                          MotionInterrupted, MotionUnknown, RecoveryRequired };

struct MotionOutcome {
  MotionPhase phase=MotionPhase::None;
  std::string job_id;

  bool block_fallback() const {
    return phase!=MotionPhase::None && phase!=MotionPhase::EmptyHome;
  }
  const char* name() const {
    switch(phase) {
      case MotionPhase::ViewNotSent: return "view_not_sent";
      case MotionPhase::PickupNotAccepted: return "pickup_not_accepted";
      case MotionPhase::EmptyHome: return "empty_home";
      case MotionPhase::ReturnUnverified: return "return_unverified";
      case MotionPhase::MotionInterrupted: return "motion_interrupted";
      case MotionPhase::MotionUnknown: return "motion_unknown";
      case MotionPhase::RecoveryRequired: return "recovery_required";
      default: return "";
    }
  }
};

struct MotionFailure : std::runtime_error {
  MotionOutcome outcome;
  MotionFailure(MotionPhase phase,const std::string& message,const std::string& job={})
    :runtime_error(message),outcome{phase,job}{}
};

// Only a terminal failed job that confirmed its own empty return can yield
// to the next arm. The worker checks payload, joints and gripper feedback.
inline MotionOutcome failed_pickup(const std::string& job,const std::string& requested_arm,
                                   const std::string& returned_arm,bool terminal_failure) {
  const bool empty=terminal_failure && !job.empty() && (returned_arm=="left" || returned_arm=="right")
    && (requested_arm==returned_arm || requested_arm=="auto");
  return {empty ? MotionPhase::EmptyHome : MotionPhase::ReturnUnverified,job};
}

// Read the validated XML without changing the task or its execution hash.
// Only a consecutive run-view / run-pick pair has this dependency. Printer
// beds have their own registration and are not selected via search surfaces.
inline void discover_pickup_views(const tinyxml2::XMLElement& parent,PickupViews& views) {
  const bool serial=std::string_view(parent.Name())=="Sequence";
  for(auto view=parent.FirstChildElement();view;view=view->NextSiblingElement()) {
    discover_pickup_views(*view,views);
    const auto pick=view->NextSiblingElement();
    if(serial && pick && std::string_view(view->Name())=="MtcTask" && view->Attribute("operation","run") &&
       std::string_view(pick->Name())=="MtcTransfer" && pick->Attribute("operation","run") &&
       pick->Attribute("destination","held_home") && pick->Attribute("source","utm_platen"))
      views.emplace(view->Attribute("name"),pick->Attribute("source"));
  }
}

template<class Read>
void require_pickup_view(const PickupViews& views,const std::string& id,Read read) {
  const auto view=views.find(id);
  if(view==views.end())return;
  try {
    const auto available=read();
    if(std::find(available.begin(),available.end(),view->second)!=available.end())return;
  } catch(const std::exception& e) {
    throw MotionFailure(MotionPhase::ViewNotSent,"MTC observation not sent: cannot verify "+view->second+": "+e.what());
  }
  throw MotionFailure(MotionPhase::ViewNotSent,"MTC observation not sent: "+view->second+" unavailable in the current workcell");
}

inline void check_pickup_acceptance(bool accepted,bool executing_pick,const std::string& reason) {
  if(accepted)return;
  const auto detail="MTC transfer rejected: "+reason;
  if(executing_pick)throw MotionFailure(MotionPhase::PickupNotAccepted,detail);
  throw std::runtime_error(detail);
}
} // namespace rebot_bt
