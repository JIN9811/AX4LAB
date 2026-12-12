#include "rebot_bt_console/native_guard.hpp"
#include <stdexcept>
#include <string>
#include <iostream>
int main() {
  bool canceled=false,unknown=false;std::string error;
  try {
    rebot_bt::guard_accepted_action([](bool&){throw std::runtime_error("result transport lost");},[&]{canceled=true;},[&]{unknown=true;});
  }catch(const std::exception& e){error=e.what();}
  if(!canceled || !unknown || error.rfind("UNKNOWN:",0)!=0)
    throw std::runtime_error("Accepted action result error must cancel and block replacement");
  canceled=false;unknown=false;
  try {
    rebot_bt::guard_accepted_action([](bool& terminal){terminal=true;throw std::runtime_error("known aborted");},[&]{canceled=true;},[&]{unknown=true;});
  }catch(const std::exception&){}
  if(canceled || unknown)throw std::runtime_error("Known terminal failure must remain retryable");
  unknown=false;
  try {
    rebot_bt::guard_accepted_action([](bool&){throw std::runtime_error("unknown status");},[]{throw std::runtime_error("cancel unavailable");},[&]{unknown=true;});
  }catch(const std::exception&){}
  if(!unknown)throw std::runtime_error("Failed cancel must not clear uncertainty");
  std::cout<<"accepted native action exception guard passed\n";
}
