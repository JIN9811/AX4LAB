#pragma once
#include "rebot_bt_console/validation.hpp"
#include "rebot_bt_console/model_fingerprint.hpp"
#include <nlohmann/json.hpp>
#include <openssl/sha.h>
#include <array>
#include <algorithm>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
namespace rebot_bt {
using Json=nlohmann::json;
constexpr size_t max_trajectory_bytes=64*1024*1024,max_trajectory_points=180001;
struct RecordedPoint {double time;std::vector<double> positions;};
struct RecordedTrajectory {std::string id,name,arm;std::vector<std::string> joints,joint_units;std::vector<RecordedPoint> points;};
inline std::vector<std::string> teaching_joints(const std::string& arm) {
  require(arm=="left"||arm=="right"||arm=="both","Invalid recorded arm");
  std::vector<std::string> names;
  for(const std::string side:{"left","right"})if(arm==side||arm=="both") {
    for(int i=1;i<=6;i++)names.push_back(side+"_joint"+std::to_string(i));
    names.push_back(side+"_gripper_joint1");names.push_back(side+"_gripper_joint2");
  }return names;
}
inline std::string model_fingerprint(const std::string& urdf,const std::string& srdf) {
  auto bytes=rebot_model_fingerprint::stable_urdf(urdf)+std::string(1,'\0')+srdf;unsigned char digest[SHA256_DIGEST_LENGTH];
  SHA256(reinterpret_cast<const unsigned char*>(bytes.data()),bytes.size(),digest);
  std::ostringstream out;for(auto b:digest)out<<std::hex<<std::setfill('0')<<std::setw(2)<<static_cast<unsigned>(b);return out.str();
}
inline void exact_keys(const Json& value,const std::set<std::string>& keys) {
  require(value.is_object()&&value.size()==keys.size(),"Invalid recording schema");
  for(const auto& key:keys)require(value.contains(key),"Recording missing "+key);
}
inline RecordedTrajectory parse_trajectory(const Json& j,const std::string& id,const std::string& robot,const std::string& fingerprint) {
  exact_keys(j,{"schema_version","id","name","arm","robot","model_sha256","source","units","created_at","joint_names","joint_units","points"});
  require(j.at("schema_version").is_number_integer()&&j.at("schema_version")==1,"Unsupported recording schema");
  require(identifier(id)&&j.at("id")==id,"Recording id mismatch");
  require(j.at("robot")==robot&&j.at("model_sha256")==fingerprint,"Recording robot model mismatch");
  require(j.at("source")=="/hardware/joint_states"&&j.at("units")=="ros_joint","Recording source/units mismatch");
  RecordedTrajectory t;t.id=id;t.name=j.at("name").get<std::string>();t.arm=j.at("arm").get<std::string>();
  require(!t.name.empty()&&t.name.size()<=320,"Invalid recording name");
  const auto created=j.at("created_at").get<std::string>();
  require(std::regex_match(created,std::regex("[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})")),"Invalid recording timestamp");
  t.joints=j.at("joint_names").get<std::vector<std::string>>();const auto expected=teaching_joints(t.arm);
  require(t.joints.size()==expected.size()&&std::set<std::string>(t.joints.begin(),t.joints.end())==std::set<std::string>(expected.begin(),expected.end()),"Recording must include all selected arm and gripper joints exactly once");
  t.joint_units=j.at("joint_units").get<std::vector<std::string>>();
  require(t.joint_units.size()==t.joints.size(),"Incomplete recorded joint units");
  for(const auto& unit:t.joint_units)require(unit=="rad"||unit=="m","Invalid recorded joint unit");
  const auto& points=j.at("points");require(points.is_array()&&points.size()>=2&&points.size()<=max_trajectory_points,"Invalid recording sample count");
  double previous=-1;
  for(const auto& row:points) {
    exact_keys(row,{"time_from_start_s","positions"});require(row.at("time_from_start_s").is_number(),"Invalid recording time");
    RecordedPoint p;p.time=row.at("time_from_start_s").get<double>();
    require(std::isfinite(p.time)&&p.time>previous&&p.time<=3600&&(previous>=0||p.time==0),"Recording times must start at zero and strictly increase");
    require(row.at("positions").is_array()&&row.at("positions").size()==t.joints.size(),"Partial recorded joint state");
    for(const auto& value:row.at("positions")){require(value.is_number(),"Invalid recorded position");double q=value.get<double>();require(std::isfinite(q),"Nonfinite recorded position");p.positions.push_back(q);}
    previous=p.time;t.points.push_back(std::move(p));
  }return t;
}
inline RecordedTrajectory read_trajectory(const std::string& directory,const std::string& id,const std::string& robot,const std::string& fingerprint) {
  require(identifier(id),"Invalid trajectory id");
  const int dir=open(directory.c_str(),O_RDONLY|O_DIRECTORY|O_CLOEXEC);require(dir>=0,"Recording directory unavailable");
  const int file=openat(dir,(id+".json").c_str(),O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);close(dir);require(file>=0,"Recording unavailable or unsafe path");
  struct Close {int fd;~Close(){close(fd);}} closer{file};struct stat statbuf{};
  require(fstat(file,&statbuf)==0&&S_ISREG(statbuf.st_mode)&&statbuf.st_size>0&&static_cast<size_t>(statbuf.st_size)<=max_trajectory_bytes,"Invalid recording file size/type");
  std::string bytes;bytes.reserve(statbuf.st_size);std::array<char,16384> buffer;
  while(true){const auto n=read(file,buffer.data(),buffer.size());require(n>=0,"Recording read failed");if(n==0)break;require(bytes.size()+n<=max_trajectory_bytes,"Recording too large");bytes.append(buffer.data(),n);}
  // Reject duplicate object keys as well as ordinary malformed JSON.
  std::vector<std::set<std::string>> keys;
  auto parsed=Json::parse(bytes,[&](int,Json::parse_event_t event,Json& value){
    if(event==Json::parse_event_t::object_start)keys.emplace_back();
    else if(event==Json::parse_event_t::key)require(keys.back().insert(value.get<std::string>()).second,"Duplicate recording key");
    else if(event==Json::parse_event_t::object_end)keys.pop_back();return true;
  });return parse_trajectory(parsed,id,robot,fingerprint);
}
// Monotone cubic Hermite slopes preserve recorded values without inter-sample overshoot.
// Endpoints stop; compatible with the existing q/v cubic physical sampler.
inline std::vector<std::vector<double>> trajectory_velocities(const RecordedTrajectory& t) {
  std::vector<std::vector<double>> v(t.points.size(),std::vector<double>(t.joints.size(),0.));
  for(size_t i=1;i+1<t.points.size();i++)for(size_t j=0;j<t.joints.size();j++){
    const double h0=t.points[i].time-t.points[i-1].time,h1=t.points[i+1].time-t.points[i].time;
    const double d0=(t.points[i].positions[j]-t.points[i-1].positions[j])/h0,d1=(t.points[i+1].positions[j]-t.points[i].positions[j])/h1;
    if(d0*d1>0){const double w0=2*h1+h0,w1=h1+2*h0;v[i][j]=(w0+w1)/(w0/d0+w1/d1);}
  }return v;
}
// Same model-to-motor conversion as existing planning_gripper.trajectory_target.
// This validates feasibility only: measured samples are never clamped.
inline void validate_physical_gripper(double first,double second,double closed=0.,double opened=.0471238898038469) {
  require(std::isfinite(closed)&&std::isfinite(opened)&&opened>closed,"Invalid calibrated gripper range");
  const double motor_per_metre=4.71238898038469/(opened-closed);
  const double a=(first-closed)*motor_per_metre,b=(second-closed)*motor_per_metre;
  require(std::isfinite(a)&&std::isfinite(b)&&std::abs(a-b)<=.02,"Recorded gripper fingers do not share one motor target");
  require(a>=-1e-12&&a<=4.71238898038469+1e-12,"Recorded gripper target outside existing 0..270 degree command range");
}
inline std::array<double,4> cubic_coefficients(double a,double b,double va,double vb,double dt) {
  return {a,dt*va,3*(b-a)-dt*(2*va+vb),-2*(b-a)+dt*(va+vb)};
}
inline double cubic_value(const std::array<double,4>& c,double u){return ((c[3]*u+c[2])*u+c[1])*u+c[0];}
inline double cubic_velocity(const std::array<double,4>& c,double u,double dt){return (3*c[3]*u*u+2*c[2]*u+c[1])/dt;}
inline double cubic_abs_peak(const std::array<double,4>& c) {
  double peak=std::max(std::abs(cubic_value(c,0)),std::abs(cubic_value(c,1)));
  auto check=[&](double u){if(u>0&&u<1)peak=std::max(peak,std::abs(cubic_value(c,u)));};
  if(std::abs(c[3])<1e-18){if(std::abs(c[2])>1e-18)check(-c[1]/(2*c[2]));}
  else {const double discriminant=4*c[2]*c[2]-12*c[3]*c[1];if(discriminant>=0){const double root=std::sqrt(discriminant);check((-2*c[2]+root)/(6*c[3]));check((-2*c[2]-root)/(6*c[3]));}}
  return peak;
}
inline std::pair<double,double> cubic_peaks(const std::array<double,4>& c,double dt) {
  double velocity=std::max(std::abs(cubic_velocity(c,0,dt)),std::abs(cubic_velocity(c,1,dt)));
  if(std::abs(c[3])>1e-18){double u=-c[2]/(3*c[3]);if(u>0&&u<1)velocity=std::max(velocity,std::abs(cubic_velocity(c,u,dt)));}
  return {velocity,std::max(std::abs(2*c[2]),std::abs(6*c[3]+2*c[2]))/(dt*dt)};
}
}
