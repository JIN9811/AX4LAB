#include "rebot_bt_console/owner_health.hpp"
#include <stdexcept>
#include <iostream>
int main() {
  auto good=nlohmann::json{{"enabled",true},{"fault",""},{"hold_requested",false},{"gravity_compensation",true},{"gravity_ready",true}};
  auto gap=good;
  gap["gravity_ready"]=false;
  gap["feedback_errors"]=nlohmann::json::object();
  for(const auto* key:{"gravity_rearm","released_sides","off_unconfirmed"})gap[key]=nlohmann::json::array();
  for(const auto* arm:{"left","right"}) {
    gap["tracking"][arm]=false;
    gap["teaching"][arm]["phase"]="HOLD";
    for(const auto* key:{"raw","last_submitted_arm_rad","commanded_velocity"})
      gap[key][arm]=std::vector<double>(6,0.);
  }
  if(!rebot_bt::waiting_at_home(gap) || rebot_bt::owner_healthy(gap))
    throw std::runtime_error("Idle feedback wait must not enable motion");
  for(auto patch:{nlohmann::json{{"fault","motor fault"}},nlohmann::json{{"tracking",{{"left",true}}}},
                  nlohmann::json{{"hold_requested",true}},nlohmann::json{{"gravity_rearm",{"left"}}},
                  nlohmann::json{{"released_sides",{"right"}}}}) {
    auto bad=gap;bad.update(patch);
    if(rebot_bt::waiting_at_home(bad))throw std::runtime_error("Not an idle gravity gap");
  }
  gap["raw"]["right"][1]=.1;
  if(rebot_bt::waiting_at_home(gap))throw std::runtime_error("Not at home");
  if(!rebot_bt::owner_healthy(good))throw std::runtime_error("Existing owner's empty fault string must be healthy");
  if(!rebot_bt::owner_recoverable(good))throw std::runtime_error("Idle armed owner must allow recovery");
  auto off=good;off["enabled"]=false;off["released_sides"]={"left","right"};off["hold_requested"]=true;off["gravity_ready"]=false;
  if(!rebot_bt::owner_recoverable(off) || rebot_bt::owner_healthy(off))
    throw std::runtime_error("Torque OFF must allow software recovery but never execution");
  for(auto patch:{nlohmann::json{{"fault","motor fault"}},nlohmann::json{{"tracking",{{"left",true}}}},
                  nlohmann::json{{"feedback_errors",{{"left","missing"}}}},nlohmann::json{{"released_sides",{"left"}}}}) {
    auto bad=off;bad.update(patch);
    if(rebot_bt::owner_recoverable(bad))throw std::runtime_error("Unsafe or incomplete OFF state must block recovery");
  }
  auto recovering=good;recovering["recovery"]={{"busy",true}};
  if(rebot_bt::owner_healthy(recovering))throw std::runtime_error("Active recovery must block readiness");
  recovering["recovery"]["busy"]=false;
  if(!rebot_bt::owner_healthy(recovering))throw std::runtime_error("Idle recovery must preserve healthy readiness");
  for(auto value:{nlohmann::json("motor fault"),nlohmann::json(true),nlohmann::json(3)}) {
    auto bad=good;bad["fault"]=value;
    if(rebot_bt::owner_healthy(bad))throw std::runtime_error("Fault must block readiness");
  }
  good["gravity_ready"]=false;
  if(rebot_bt::owner_healthy(good))throw std::runtime_error("Missing gravity support must block readiness");
  std::cout<<"owner health compatibility passed\n";
}
