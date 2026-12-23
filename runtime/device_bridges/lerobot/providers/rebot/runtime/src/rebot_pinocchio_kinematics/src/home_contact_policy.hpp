#pragma once
#include <moveit/planning_scene/planning_scene.hpp>
#include <map>
#include <algorithm>
#include <cmath>

// Retain measured state and the official ACM. At the observed folded home,
// allow only the known link2/link5 self-contact to stay equal or get shallower.
// Every other contact, newly introduced pair, or deeper overlap is rejected.
// This is an explicit recovery policy, NOT proof that the mesh contact is false.
namespace home_contact {
inline constexpr double INITIAL_OVERLAP_TOLERANCE_M=0.003;
using Pair=std::pair<std::string,std::string>;
using Depths=std::map<Pair,double>;
inline Depths depths(const planning_scene::PlanningScene& scene,
                     const moveit::core::RobotState& state,const std::string& group="") {
  collision_detection::CollisionRequest request;request.group_name=group;
  request.contacts=true;request.max_contacts=10000;request.max_contacts_per_pair=10000;
  collision_detection::CollisionResult result;scene.checkCollision(request,result,state);
  Depths d;
  for(const auto& entry:result.contacts) {
    auto p=entry.first;if(p.second<p.first)std::swap(p.first,p.second);
    for(const auto& c:entry.second)d[p]=std::max(d[p],c.depth);
  }
  // Fail closed if contact detail was omitted or truncated.
  if((result.collision && d.empty()) || result.contact_count>=request.max_contacts)
    d[{"unknown","unknown"}]=1.;
  return d;
}
inline bool known(const Pair& p) {
  return p==Pair{"left_link2","left_link5"} || p==Pair{"right_link2","right_link5"};
}
inline bool allowed(const Depths& initial,const Depths& candidate) {
  for(const auto& [pair,depth]:candidate) {
    auto old=initial.find(pair);
    if(!known(pair) || old==initial.end() || !std::isfinite(depth) || depth<0. ||
       !std::isfinite(old->second) || depth>old->second+1e-9)return false;
  }
  return true;
}
}
