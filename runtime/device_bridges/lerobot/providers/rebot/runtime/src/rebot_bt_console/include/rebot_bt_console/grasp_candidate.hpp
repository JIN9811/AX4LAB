#pragma once
#include "rebot_bt_console/validation.hpp"
#include <geometry_msgs/msg/pose_stamped.hpp>
#include <nlohmann/json.hpp>
#include <chrono>

namespace rebot_bt {
inline std::string grasp_arm(const std::string& group) {
  require(group=="left_arm" || group=="right_arm","Grasp requires one arm");
  return group=="left_arm"?"left":"right";
}

struct GraspCandidate {
  std::string backend,run;
  int64_t index;
  double captured_at;
  geometry_msgs::msg::PoseStamped pregrasp,grasp;
  void check_age() const {
    const double now=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
    require(captured_at<=now && now-captured_at<=120.,"grasp capture expired or timestamp is in the future");
  }
  bool same_selection(const GraspCandidate& other) const {
    return backend==other.backend && run==other.run && index==other.index && captured_at==other.captured_at &&
           pregrasp==other.pregrasp && grasp==other.grasp;
  }
  std::string description() const {return backend+" "+run+" #"+std::to_string(index);}
};

inline geometry_msgs::msg::PoseStamped grasp_pose(const nlohmann::json& value) {
  const auto& xyz=value.at("position");
  const auto& xyzw=value.at("orientation");
  require(xyz.is_array() && xyz.size()==3 && xyzw.is_array() && xyzw.size()==4,"Malformed grasp TCP pose");
  for(const auto* values:{&xyz,&xyzw})
    for(const auto& component:*values)
      require(component.is_number() && std::isfinite(component.get<double>()),"Invalid grasp pose component");
  geometry_msgs::msg::PoseStamped pose;
  pose.header.frame_id="world";
  auto& p=pose.pose.position; p.x=xyz[0];p.y=xyz[1];p.z=xyz[2];
  auto& q=pose.pose.orientation; q.x=xyzw[0];q.y=xyzw[1];q.z=xyzw[2];q.w=xyzw[3];
  require(std::abs(q.x*q.x+q.y*q.y+q.z*q.z+q.w*q.w-1.)<1e-5,"Invalid grasp orientation quaternion");
  return pose;
}

inline std::vector<GraspCandidate> parse_grasp_candidates(const std::string& message,const std::string& arm) {
  const auto value=nlohmann::json::parse(message);
  const auto backend=value.at("backend").get<std::string>();
  require(value.at("arm")==arm && value.at("frame")=="world","Candidate arm or frame mismatch");
  require(backend=="graspnet" || backend=="yolo_obb" || backend=="yolo_foundationpose","Unknown grasp backend");
  const auto run=value.at("run_id").get<std::string>();
  require(!run.empty() && run.size()<=256,"Missing or invalid grasp capture run");
  require(value.at("captured_at").is_number(),"Invalid grasp capture timestamp");
  auto entry=[&](const nlohmann::json& row) {
    const auto& index=row.at("index");
    require(index.is_number_integer() && index.get<int64_t>()>=0,"Invalid grasp candidate index");
    return GraspCandidate{backend,run,index.get<int64_t>(),value.at("captured_at").get<double>(),
                          grasp_pose(row.at("pregrasp")),grasp_pose(row.at("grasp"))};
  };
  const auto selected=entry(value);
  selected.check_age();
  if(!value.contains("candidates"))return {selected};
  const auto& rows=value.at("candidates");
  require(rows.is_array() && !rows.empty() && rows.size()<=5,"Expected one to five ranked grasp candidates");
  std::vector<GraspCandidate> choices;
  std::set<int64_t> indices;
  for(const auto& row:rows) {
    choices.push_back(entry(row));
    require(indices.insert(choices.back().index).second,"Duplicate grasp candidate index");
  }
  require(selected.same_selection(choices.front()),"Selected grasp candidate must be first in ranked list");
  return choices;
}
}  // namespace rebot_bt
