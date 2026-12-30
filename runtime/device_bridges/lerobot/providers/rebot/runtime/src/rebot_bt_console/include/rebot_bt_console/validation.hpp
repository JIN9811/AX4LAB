#pragma once
#include "rebot_bt_console/mtc_task_spec.hpp"
#include <tinyxml2.h>
#include "rebot_bt_console/pickup_admission.hpp"
#include <algorithm>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <map>
#include <nlohmann/json.hpp>
#include <regex>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>
namespace rebot_bt {
inline void require(bool ok,const std::string& error) { if(!ok) throw std::invalid_argument(error); }
inline bool identifier(const std::string& v) {
  static const std::regex pattern("[A-Za-z0-9][A-Za-z0-9_-]{0,63}");
  return std::regex_match(v,pattern);
}
inline std::string attr(const tinyxml2::XMLElement* e,const char* key) {
  const char* value=e->Attribute(key); require(value!=nullptr,std::string("Missing ")+key);
  return value;
}
inline double number(const tinyxml2::XMLElement* e,const char* key,double low,double high,bool low_open=false,bool integer=false) {
  auto value=attr(e,key);size_t end=0;double n=std::stod(value,&end);
  require(end==value.size() && std::isfinite(n) && (low_open?n>low:n>=low) && n<=high && (!integer || std::floor(n)==n),std::string("Invalid ")+key);
  return n;
}
inline void attributes(const tinyxml2::XMLElement* e,const std::set<std::string>& allowed) {
  for(auto a=e->FirstAttribute();a;a=a->Next()) {
    const std::string value=a->Value();
    require(allowed.count(a->Name()),std::string("Unsupported attribute: ")+a->Name());
    require(value.find_first_of("{}") == std::string::npos,"Blackboard expressions are unsupported");
    for(unsigned char c:value) require(c>=32,"Control characters are unsupported");
  }
}
inline std::vector<const tinyxml2::XMLElement*> children(const tinyxml2::XMLNode* e) {
  std::vector<const tinyxml2::XMLElement*> result;
  for(auto n=e->FirstChild();n;n=n->NextSibling()) {
    require(n->ToElement()!=nullptr,"Only XML elements are allowed");result.push_back(n->ToElement());
  }
  return result;
}
inline nlohmann::json vla_spec(const std::string& hex) {
  require(!hex.empty() && hex.size()<=40000 && hex.size()%2==0,"Invalid VLA payload size");
  std::string bytes;
  for(size_t i=0;i<hex.size();i+=2) {
    unsigned byte=0;
    const auto end=hex.data()+i+2;
    const auto result=std::from_chars(end-2,end,byte,16);
    require(result.ec==std::errc() && result.ptr==end,"Invalid VLA encoding");
    bytes.push_back(static_cast<char>(byte));
  }
  auto p=nlohmann::json::parse(bytes);
  require(p.is_object() && p.size()==5 && p.at("duration_s").is_number(),"Invalid VLA parameters");
  const auto op=p.at("operation").get<std::string>(),target=p.at("target").get<std::string>();
  const auto model=p.at("model").get<std::string>(),task=p.at("task_instruction").get<std::string>();
  const double seconds=p.at("duration_s");
  require(op=="load" || op=="play" || op=="load_play" || op=="unload","Invalid VLA operation");
  require(identifier(target) && model.size()<=4096 && task.size()<=8000 && seconds>=0 && seconds<=86400,"Invalid VLA settings");
  if(target=="local" && (op=="load" || op=="load_play"))require(!model.empty(),"Missing VLA model");
  if(op=="play" || op=="load_play")require(task.find_first_not_of(" \r\t\n")!=std::string::npos,"Missing VLA instruction");
  return p;
}
inline bool printer_support(const std::string& name) {
  return name=="printer_left" || name=="printer_right";
}
inline bool held_pick_source(const std::string& name) {
  return printer_support(name) || name=="utm_platen";
}
inline bool transfer_support(const std::string& name) {
  return name=="table" || name=="utm_platen" || name=="scale_pan" ||
         printer_support(name);
}
struct TreeValidation {
  PickupViews pickup_views;
  bool contains_transfer_plan=false;
  bool contains_native_plan=false;
  bool contains_native_run=false;
  bool permits_only_planning=true;

  bool plan_only() const {return (contains_transfer_plan || contains_native_plan) && permits_only_planning;}
};
inline void validate_node(const tinyxml2::XMLElement* e,size_t depth,size_t& count,std::set<std::string>& ids,
                          const std::string& tree_id,bool require_transfer_provenance,TreeValidation& validation) {
  require(++count<=256 && depth<=24,"Tree size/depth limit exceeded");
  const std::string type=e->Name(),id=attr(e,"name");
  require(identifier(id) && ids.insert(id).second,"Invalid/duplicate node id");
  const std::map<std::string,std::set<std::string>> attrs={
    {"Sequence",{"name"}},{"Fallback",{"name"}},{"Repeat",{"name","num_cycles"}},
    {"RepeatFor",{"name","seconds"}},{"RetryUntilSuccessful",{"name","num_attempts"}},
    {"RebotWait",{"name","seconds"}}, {"RebotMoveTo",{"name","group","state","velocity","acceleration","gripper_mode","payload"}},
    {"MtcMerge",{"name","left_state","right_state","velocity","acceleration"}},
    {"GraspModel",{"name","operation"}},{"GraspDetect",{"name","group"}},{"VLA",{"name","vla_spec"}},
    {"GraspCandidate",{"name","group","mode","strategy","velocity","acceleration"}},
    {"MtcTransfer",{"name","arm","source","destination","operation","task_id","revision","mtc_spec","vision_backend","through_home_to"}},
    {"MoveUntilContact",{"name","arm","source","destination","operation","task_id","revision","mtc_spec"}},
    {"ForceControlledMove",{"name","arm","source","destination","operation","task_id","revision","mtc_spec"}},
    {"MtcPrinterPick",{"name","arm","printer","operation","task_id","revision","vision_backend"}},
    {"MtcTask",{"name","mtc_task_spec","operation","velocity","acceleration"}},
    {"RebotGripper",{"name","arm","command"}}, {"ReplayTrajectory",{"name","trajectory","speed"}}};
  require(attrs.count(type),"Unsupported node: "+type);attributes(e,attrs.at(type));
  auto kids=children(e);
  const bool control=type=="Sequence" || type=="Fallback";
  const bool decorator=type=="Repeat" || type=="RepeatFor" || type=="RetryUntilSuccessful";
  if(control) require(!kids.empty(),"Empty control node");
  else if(decorator) require(kids.size()==1,"Decorator requires one child");
  else require(kids.empty(),"Leaf cannot have children");
  const bool contact=type=="MoveUntilContact" || type=="ForceControlledMove";
  if(!contact && type!="MtcTransfer" && type!="MtcPrinterPick" && type!="MtcTask" && type!="RebotWait" && !control && !decorator) validation.permits_only_planning=false;
  if(type=="Repeat") number(e,"num_cycles",1,10000,false,true);
  if(type=="RetryUntilSuccessful") number(e,"num_attempts",1,100,false,true);
  if(type=="RepeatFor") number(e,"seconds",.1,86400);
  if(type=="RebotWait") number(e,"seconds",0,3600);
  if(type=="VLA")vla_spec(attr(e,"vla_spec"));
  if(type=="MtcTask") {
    const auto spec=parse_native_mtc_spec(attr(e,"mtc_task_spec"));
    const std::string operation=e->Attribute("operation")?attr(e,"operation"):"plan";
    require(operation=="plan" || operation=="run","Invalid MTC task operation");
    if(e->Attribute("velocity"))number(e,"velocity",0,1,true);
    if(e->Attribute("acceleration"))number(e,"acceleration",0,1,true);
    if(operation=="run") {
      require(native_starts_with_current(spec.stages),
              "MTC run must begin with CurrentState or FixedState(current), optionally inside SerialContainer");
      validation.contains_native_run=true;
      validation.permits_only_planning=false;
    } else validation.contains_native_plan=true;
  }
  if(type=="MtcMerge") {
    for(const char* key:{"left_state","right_state"}) {
      const auto state=attr(e,key);
      require(!state.empty() && state.size()<=160,"Invalid stored state name");
    }
    number(e,"velocity",0,1,true);number(e,"acceleration",0,1,true);
  }
  if(type=="GraspModel") {
    const auto operation=attr(e,"operation");
    require(operation=="load" || operation=="unload","Invalid grasp model operation");
  }
  if(type=="GraspDetect" || type=="GraspCandidate") {
    const auto group=attr(e,"group");
    require(group=="left_arm" || group=="right_arm","Grasp requires one arm");
  }
  if(type=="GraspCandidate") {
    if(e->Attribute("strategy")) {
      const auto strategy=attr(e,"strategy");
      require(strategy=="selected" || strategy=="fallbacks" || strategy=="alternatives","Invalid grasp strategy");
    }
    if(e->Attribute("mode")) {
      const auto mode=attr(e,"mode");
      require(mode=="plan" || mode=="execute","Invalid grasp mode");
    }
    number(e,"velocity",0,1,true);number(e,"acceleration",0,1,true);
  }
  if(type=="MtcTransfer" || type=="MtcPrinterPick" || contact) {
    const auto arm=attr(e,"arm");
    const auto operation=attr(e,"operation");
    if(contact) {
      const auto frame=attr(e,"source");
      require((arm=="left" || arm=="right") && attr(e,"destination")==type && e->Attribute("mtc_spec")
        && (frame=="world" || frame=="tool" || printer_support(frame)), "Invalid contact stage");
    } else if(type=="MtcPrinterPick") {
      if(e->Attribute("vision_backend")) {
        const auto backend=attr(e,"vision_backend");
        require(backend=="graspnet" || backend=="yolo_foundationpose","Invalid printer pick vision backend");
      }
      require(printer_support(attr(e,"printer")),"Choose a registered printer bed");
      require(arm=="left" || arm=="right" || arm=="auto","Invalid printer pick arm");
    } else {
      const auto source=attr(e,"source"),destination=attr(e,"destination");
      if(e->Attribute("through_home_to")) {
        const auto state=attr(e,"through_home_to");
        require(source=="utm_platen" && destination=="held_home" && (arm=="left" || arm=="right") &&
                !state.empty() && state.size()<=160 && state.find_first_of("{}\r\n\t")==std::string::npos,
                "Invalid held transit state");
      }
      require(destination!="held_home" || e->Attribute("mtc_spec"), "Held home requires an MTC stage definition");
      require(destination=="held_home" || !e->Attribute("vision_backend"), "Vision backend requires a held-home destination");
      require(((source=="held" && (destination=="utm_platen" || printer_support(destination)) && e->Attribute("mtc_spec")) ||
              (transfer_support(source) && (transfer_support(destination) || (destination=="held_home" && held_pick_source(source))))) && source!=destination,
              "Choose two different registered transfer supports");
      require(arm=="left" || arm=="right" || (arm=="auto" && (source=="table" || destination=="table" || destination=="held_home")),
              "Invalid transfer arm; auto requires a table endpoint");
    }
    require(operation=="plan" || operation=="run","Invalid MTC operation");
    if(operation=="plan") validation.contains_transfer_plan=true;
    else validation.permits_only_planning=false;
    if(e->Attribute("mtc_spec")) {
      const auto spec=attr(e,"mtc_spec");
      require(!spec.empty() && spec.size()<=32768 && std::all_of(spec.begin(),spec.end(),[](char c) {
        return (c>='A' && c<='Z') || (c>='a' && c<='z') || (c>='0' && c<='9') || c=='_' || c=='-';
      }),"Invalid mtc_spec; expected unpadded base64url up to 32768 characters");
    }
    const bool has_task=e->Attribute("task_id"),has_revision=e->Attribute("revision");
    require(has_task==has_revision && (!require_transfer_provenance || has_task),
            type+" requires saved task provenance for planning");
    if(has_task) {
      require(attr(e,"task_id")==tree_id,"Transfer task id differs from tree id");
      const auto value=attr(e,"revision");
      int64_t revision=0;
      const char* end=value.data()+value.size();
      const auto parsed=std::from_chars(value.data(),end,revision);
      require(parsed.ec==std::errc{} && parsed.ptr==end && revision>0,"Invalid transfer revision");
    }
  }
  if(type=="RebotMoveTo") {
    auto group=attr(e,"group");require(group=="left_arm"||group=="right_arm"||group=="both_arms","Invalid motion group");
    auto state=attr(e,"state");require(!state.empty() && state.size()<=160,"Invalid stored state name");
    if(e->Attribute("gripper_mode")) {
      const auto mode=attr(e,"gripper_mode");require(mode=="preserve"||mode=="saved","Invalid MoveTo gripper mode");
    }
    if(e->Attribute("payload")) {
      const auto payload=attr(e,"payload");
      require(payload=="any" || payload=="specimen","Invalid MoveTo payload");
      if(payload=="specimen")
        require(group!="both_arms" && (!e->Attribute("gripper_mode") || attr(e,"gripper_mode")=="preserve"),
                "Specimen transport requires one arm and preserve gripper mode");
    }
    number(e,"velocity",0,1,true);number(e,"acceleration",0,1,true);
  }
  if(type=="ReplayTrajectory") {
    require(identifier(attr(e,"trajectory")),"Invalid trajectory id");number(e,"speed",.1,1.);
  }
  if(type=="RebotGripper") {
    auto arm=attr(e,"arm"),command=attr(e,"command");
    require(arm=="left" || arm=="right","Invalid gripper arm");
    require(command=="open" || command=="close","Invalid gripper command");
  }
  for(auto child:kids) validate_node(child,depth+1,count,ids,tree_id,require_transfer_provenance,validation);
}
inline TreeValidation validate_xml(const std::string& xml,const std::string& tree_id,bool require_transfer_provenance=false) {
  require(identifier(tree_id),"Invalid tree id");require(xml.size()<=1024*1024,"XML too large");
  require(xml.find("<!")==std::string::npos && xml.find("<?")==std::string::npos,"XML declarations/directives are unsupported");
  tinyxml2::XMLDocument doc;require(doc.Parse(xml.data(),xml.size())==tinyxml2::XML_SUCCESS,"Malformed XML");
  auto docs=children(&doc);require(docs.size()==1 && std::string(docs[0]->Name())=="root","Expected one root");
  auto root=docs[0];attributes(root,{"BTCPP_format","main_tree_to_execute"});
  require(attr(root,"BTCPP_format")=="4","BTCPP_format must be 4");
  if(root->Attribute("main_tree_to_execute")) require(attr(root,"main_tree_to_execute")==tree_id,"Wrong main tree");
  auto trees=children(root);require(trees.size()==1 && std::string(trees[0]->Name())=="BehaviorTree","Expected one BehaviorTree");
  attributes(trees[0],{"ID"});require(attr(trees[0],"ID")==tree_id,"Tree id mismatch");
  auto nodes=children(trees[0]);require(nodes.size()==1,"Expected one tree root node");
  size_t count=0;std::set<std::string> ids;TreeValidation validation;
  validate_node(nodes[0],1,count,ids,tree_id,require_transfer_provenance,validation);
  discover_pickup_views(*nodes[0],validation.pickup_views);
  return validation;
}
} // namespace rebot_bt
