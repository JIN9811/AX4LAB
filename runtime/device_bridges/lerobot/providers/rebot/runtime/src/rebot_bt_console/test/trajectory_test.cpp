#include "rebot_bt_console/trajectory.hpp"
#include <iostream>
using namespace rebot_bt;
int main() {
  Json j={{"schema_version",1},{"id","take-1"},{"name","Signed"},{"arm","left"},{"robot","fixture"},
    {"model_sha256",std::string(64,'a')},{"source","/hardware/joint_states"},{"units","ros_joint"},{"created_at","2026-11-17T10:00:00Z"},
    {"joint_names",teaching_joints("left")},{"joint_units",std::vector<std::string>(8,"rad")},{"points",Json::array()}};
  for(int i=0;i<3;i++)j["points"].push_back({{"time_from_start_s",i*.5},{"positions",std::vector<double>{i*.1,0,0,0,0,0,-.2-i*.1,.2+i*.1}}});
  auto t=parse_trajectory(j,"take-1","fixture",std::string(64,'a'));
  require(t.points[0].positions[6]==-.2,"Signed value lost");
  auto v=trajectory_velocities(t);
  require(v.front()[0]==0 && v.back()[0]==0 && v[1][0]>.1,"Continuous interior velocity missing");
  auto c=cubic_coefficients(0.,.1,0.,.2,.5);
  require(std::abs(cubic_value(c,1.)-.1)<1e-12,"Cubic endpoint incorrect");
  auto bad=j;bad["points"][1]["time_from_start_s"]=0.;
  bool rejected=false;try{parse_trajectory(bad,"take-1","fixture",std::string(64,'a'));}catch(...){rejected=true;}require(rejected,"Duplicate time accepted");
  bad=j;bad["joint_names"].erase(7);rejected=false;try{parse_trajectory(bad,"take-1","fixture",std::string(64,'a'));}catch(...){rejected=true;}require(rejected,"Partial gripper accepted");
  bad=j;bad["unknown"]=true;rejected=false;try{parse_trajectory(bad,"take-1","fixture",std::string(64,'a'));}catch(...){rejected=true;}require(rejected,"Unknown field accepted");
  validate_physical_gripper(.01,.01);
  validate_physical_gripper(.009246680715673208,.009246680715673208,.001,.009246680715673208);
  validate_physical_gripper(.025,.025,.001,.001+.008*4.71238898038469);
  rejected=false;try{validate_physical_gripper(.04,.04,.001,.001+.008*4.71238898038469);}catch(...){rejected=true;}require(rejected,"Calibrated physical motor limit not enforced");
  rejected=false;try{validate_physical_gripper(-.00001,-.00001);}catch(...){rejected=true;}require(rejected,"Negative measured closed value was not rejected before motion");
  rejected=false;try{validate_physical_gripper(.05,.05);}catch(...){rejected=true;}require(rejected,"Physical gripper travel limit not enforced");
  rejected=false;try{validate_physical_gripper(.01,.02);}catch(...){rejected=true;}require(rejected,"Independent finger command accepted");
  require(model_fingerprint("robot","semantic")=="03d8f000bf408f4410d6b0f15e74d23352212b98a5b0c83006bcae9dbb99b451","Fingerprint differs from Python");
  const std::string seed_a="<robot><joint><limit upper='1'/></joint><ros2_control name='robot' type='system'><joint name='left_joint1'><state_interface name='position'><param name='initial_value'>0.12</param></state_interface></joint></ros2_control></robot>";
  auto seed_b=seed_a;seed_b.replace(seed_b.find("0.12"),4,"-2.56789");
  require(model_fingerprint(seed_a,"semantic")==model_fingerprint(seed_b,"semantic"),"Startup measured pose changed model fingerprint");
  auto changed=seed_a;changed.replace(changed.find("upper='1'"),9,"upper='2'");
  require(model_fingerprint(seed_a,"semantic")!=model_fingerprint(changed,"semantic"),"Joint limits were excluded from fingerprint");
  require(model_fingerprint(seed_a,"semantic")!=model_fingerprint(seed_a,"changed semantic"),"SRDF was excluded from fingerprint");
  const std::string outside="<robot><param name='initial_value'>0.12</param></robot>";
  auto outside_changed=outside;outside_changed.replace(outside_changed.find("0.12"),4,"2.0");
  require(model_fingerprint(outside,"semantic")!=model_fingerprint(outside_changed,"semantic"),"Unrelated initial_value parameter was excluded");
  std::cout<<"recording validation and continuous cubic interpolation passed\n";
}
