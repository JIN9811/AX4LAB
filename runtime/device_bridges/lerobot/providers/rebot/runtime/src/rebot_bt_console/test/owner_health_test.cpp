#include "rebot_bt_console/owner_health.hpp"
#include <stdexcept>
#include <iostream>
int main() {
  auto good=nlohmann::json{{"enabled",true},{"fault",""},{"hold_requested",false},{"gravity_compensation",true},{"gravity_ready",true}};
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
