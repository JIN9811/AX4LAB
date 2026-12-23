#include "rebot_bt_console/pickup_admission.hpp"
#include <cassert>
#include <fstream>
#include <iostream>
#include <sstream>
using namespace rebot_bt;

template<class Work>
void blocked(Work work,const std::string& detail) {
  try { work(); assert(false); }
  catch(const MotionFailure& e) {assert(std::string(e.what()).find(detail)!=std::string::npos);}
}

PickupViews inspect(const std::string& xml) {
  tinyxml2::XMLDocument doc;
  assert(doc.Parse(xml.c_str())==tinyxml2::XML_SUCCESS);
  PickupViews views;
  discover_pickup_views(*doc.RootElement(),views);
  return views;
}

int main(int argc,char** argv) {
  if(argc==2) {
    std::ifstream file(argv[1]); assert(file);
    std::ostringstream contents; contents<<file.rdbuf();
    for(const auto& [node,source]:inspect(contents.str())) std::cout<<node<<" "<<source<<"\n";
    return 0;
  }
  auto views=inspect(R"(<Fallback>
    <Sequence><MtcTask name="first" operation="run"/><MtcTransfer operation="run" source="utm_platen" destination="held_home"/></Sequence>
    <Sequence><MtcTask name="second" operation="run"/><MtcTransfer operation="run" source="utm_platen" destination="held_home"/></Sequence>
  </Fallback>)");
  assert((views==PickupViews{{"first","utm_platen"},{"second","utm_platen"}}));
  // Transfer to the platen uses its existing placement policy. Printer beds
  // use their own D405 registration. Plans, releases and unrelated views do not probe.
  assert(inspect(R"(<Sequence>
    <MtcTask name="planning" operation="plan"/><MtcTransfer operation="run" source="utm_platen" destination="held_home"/>
    <MtcTask name="preview" operation="run"/><MtcTransfer operation="plan" source="utm_platen" destination="held_home"/>
    <MtcTask name="bed" operation="run"/><MtcTransfer operation="run" source="printer_left" destination="held_home"/>
    <MtcTask name="table" operation="run"/><MtcTransfer operation="run" source="table" destination="utm_platen"/>
    <MtcTask name="release" operation="run"/>
  </Sequence>)").empty());
  assert(inspect(R"(<Fallback><MtcTask name="independent" operation="run"/><MtcTransfer operation="run" source="utm_platen" destination="held_home"/></Fallback>)").empty());
  // An unacknowledged, canceled or incomplete return cannot continue, even if
  // its diagnostic happens to mention "HOME". No message parsing is involved.
  assert(!MotionOutcome{}.block_fallback());
  for(auto phase:{MotionPhase::MotionUnknown,MotionPhase::MotionInterrupted,
                  MotionPhase::ViewNotSent,MotionPhase::PickupNotAccepted,MotionPhase::RecoveryRequired})
    assert((MotionOutcome{phase,{}}.block_fallback()));
  auto completed=failed_pickup("123","left","left",true);
  assert(!completed.block_fallback() && completed.phase==MotionPhase::EmptyHome && completed.job_id=="123");
  assert(std::string(completed.name())=="empty_home");
  assert(failed_pickup("123","right","left",true).block_fallback());
  assert(failed_pickup("123","left","",true).block_fallback());
  assert(failed_pickup("123","left","left",false).block_fallback());
  assert(failed_pickup("","left","left",true).block_fallback());
  assert(failed_pickup("123","auto","unknown",true).block_fallback());
  assert(!failed_pickup("123","auto","right",true).block_fallback());
  int calls=0;
  bool up=true;
  auto read=[&]{++calls;return up?std::vector<std::string>{"table","utm_platen"}:std::vector<std::string>{"table"};};
  require_pickup_view(views,"release",read); assert(calls==0);
  require_pickup_view(views,"first",read);
  up=false;
  blocked([&]{require_pickup_view(views,"first",read);},"utm_platen");
  blocked([&]{require_pickup_view(views,"second",read);},"utm_platen");
  assert(calls==3);
  blocked([&]{require_pickup_view(views,"first",[]()->std::vector<std::string>{
    throw std::runtime_error("failed status");});},"failed status");
  // Differentiate a refused transfer after observation from a normal accepted
  // worker failure. No inference from a particular device error string.
  const std::string failure="utm_platen unavailable in the current workcell";
  blocked([&]{check_pickup_acceptance(false,true,failure);},failure);
  blocked([&]{check_pickup_acceptance(false,true,"another refusal");},"another refusal");
  check_pickup_acceptance(true,true,"");
  try {check_pickup_acceptance(false,false,failure); assert(false);}
  catch(const MotionFailure&) { assert(false); }
  catch(const std::runtime_error& e) { assert(std::string(e.what())=="MTC transfer rejected: "+failure); }
}
