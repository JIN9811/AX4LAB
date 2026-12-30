#include "rebot_bt_console/validation.hpp"
#include <nlohmann/json.hpp>
#include <iostream>
#include <stdexcept>
#include <vector>
namespace {
using Json = nlohmann::json;
using rebot_bt::NativeStageKind;

std::string encode(const Json& value) {
  static constexpr char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
  std::string result;
  unsigned bits = 0, remaining = 0;
  for (const unsigned char character : value.dump()) {
    bits = (bits << 8) | character;
    remaining += 8;
    while (remaining >= 6) {
      remaining -= 6;
      result += alphabet[(bits >> remaining) & 63];
    }
  }
  if (remaining) result += alphabet[(bits << (6 - remaining)) & 63];
  return result;
}

Json stage(const std::string& id, const std::string& type, const Json& params = Json::object()) {
  return Json{{"id", id}, {"type", type}, {"name", id}, {"params", params}};
}

Json graph(std::initializer_list<Json> nodes, bool serial = true) {
  Json result{{"nodes", Json(nodes)}, {"edges", Json::array()}};
  if (serial)
    for (size_t i = 1; i < result["nodes"].size(); ++i)
      result["edges"].push_back({{"from", result["nodes"][i - 1]["id"]}, {"to", result["nodes"][i]["id"]}});
  return result;
}

Json task(Json body, const std::string& group = "right_arm") {
  body["group"] = group;
  return body;
}

Json container(const std::string& id, const std::string& type, const Json& children) {
  auto value = stage(id, type);
  value["children"] = children;
  return value;
}

void assert_true(bool condition, const char* message) {
  if (!condition) throw std::runtime_error(message);
}

void rejects(const Json& spec) {
  try { rebot_bt::parse_native_mtc_spec(encode(spec)); }
  catch (const std::exception&) { return; }
  throw std::runtime_error("Accepted invalid MTC graph: " + spec.dump());
}

void test_native_spec() {
  const auto current = stage("current", "CurrentState");
  const auto fixed = stage("fixed", "FixedState", {{"state", "current"}});
  const auto motion = stage("move", "MoveTo", {{"pose", "home"}, {"solver", "joint"}});
  const auto pose = stage("pose", "GeneratePose", {{"frame", "robot/world"}, {"xyz_m", {0., 0., 0.}},
                          {"quaternion_xyzw", {0., 0., 0., 1.}}, {"monitor", "current"}});
  auto ik = stage("ik", "ComputeIK", {{"group", "right_arm"}, {"eef", "right_gripper"},
                  {"ik_frame", "right_tcp"}, {"max_solutions", 8}, {"min_solution_distance", 0.}, {"timeout", 1.}});
  ik["children"] = graph({pose}, false);
  const auto parsed = rebot_bt::parse_native_mtc_spec(encode(task(graph({current, ik}))));
  assert_true(parsed.stages[1].kind == NativeStageKind::ComputeIK && parsed.stages[1].max_solutions == 8 &&
              parsed.stages[1].children[0].monitor == "current" &&
              parsed.stages[1].children[0].pose_frame == "robot/world", "IK/pose fields were lost");

  // Serial paths follow edges even when editor array order is different.
  auto reordered = task(graph({current, motion}));
  std::swap(reordered["nodes"][0], reordered["nodes"][1]);
  assert_true(rebot_bt::parse_native_mtc_spec(encode(reordered)).stages.front().id == "current",
              "Serial stages were not ordered by edges");
  for (const std::string type : {"Alternatives", "Fallbacks", "Merger"}) {
    auto left = motion;
    left["id"] = "left";
    left["params"]["group"] = "left_arm";
    auto right = motion;
    right["id"] = "right";
    right["params"]["group"] = "right_arm";
    const auto parallel = container("parallel", type, graph({left, right}, false));
    const auto spec = rebot_bt::parse_native_mtc_spec(encode(task(graph({current, parallel}), "both_arms")));
    assert_true(spec.group == "both_arms" && spec.stages[1].children[0].id == "left" &&
                spec.stages[1].children[1].group == "right_arm", "Parallel priority/groups were lost");
  }
  const auto serial = container("serial", "SerialContainer", graph({current, motion}));
  assert_true(rebot_bt::native_starts_with_current(rebot_bt::parse_native_mtc_spec(encode(task(graph({serial})))).stages),
              "Nested CurrentState should be a physical start");
  const auto nested_fixed = container("outer", "SerialContainer", graph({container("inner", "SerialContainer", graph({fixed}))}));
  assert_true(rebot_bt::native_starts_with_current(rebot_bt::parse_native_mtc_spec(encode(task(graph({nested_fixed})))).stages),
              "Nested FixedState(current) should be a physical start");
  const auto alternatives = container("choices", "Alternatives", graph({current}, false));
  assert_true(!rebot_bt::native_starts_with_current(rebot_bt::parse_native_mtc_spec(encode(task(graph({alternatives})))).stages),
              "Parallel container cannot substitute a physical start");

  // No inherited FixedState requirement inside propagating branches.
  rebot_bt::parse_native_mtc_spec(encode(task(graph({current, container("branch", "SerialContainer", graph({motion}))}))));
  for (const std::string group : {"left_arm", "right_arm", "both_arms", "left_gripper", "right_gripper"}) {
    auto move = motion;
    move["params"]["group"] = group;
    rebot_bt::parse_native_mtc_spec(encode(task(graph({fixed, move}))));
    rebot_bt::parse_native_mtc_spec(encode(task(graph({current, stage("relative", "MoveRelative",
      {{"group", group}, {"frame", "tool"}, {"axis", "x"}, {"distance_m", -.02}})}))));
    auto end = fixed;
    end["id"] = "end";
    rebot_bt::parse_native_mtc_spec(encode(task(graph({fixed, stage("connect", "Connect", {{"group", group}, {"solver", "ompl"}}), end}))));
  }

  auto grasp = stage("grasp", "GenerateGraspPose", {{"object", "part"}, {"eef", "right_gripper"},
    {"pregrasp", "open"}, {"grasp", "closed"}, {"angle_delta", .5}, {"monitor", "current"}});
  auto place = pose;
  place["id"] = "place";
  place["type"] = "GeneratePlacePose";
  place["params"]["object"] = "part";
  for (const auto& generator : {grasp, place}) {
    auto wrapper = ik;
    wrapper["children"] = graph({generator}, false);
    rebot_bt::parse_native_mtc_spec(encode(task(graph({current, wrapper}))));
  }
  for (const std::string operation : {"attach", "detach", "allow_collision", "forbid_collision"}) {
    const auto modify = stage("scene", "ModifyPlanningScene", {{"operation", operation}, {"object", "part"},
      {"link", "right_tcp"}, {"links", {"right_finger", "right_tcp"}}});
    const auto spec = rebot_bt::parse_native_mtc_spec(encode(task(graph({current, modify}))));
    assert_true(spec.stages[1].operation == operation && spec.stages[1].links.size() == 2,
                "Scene operation fields were lost");
  }

  // Old interface rejection remains in force for wholly legacy flat tasks.
  rejects(task(graph({motion})));
  auto second_fixed = fixed;
  second_fixed["id"] = "second";
  rejects(task(graph({fixed, second_fixed})));
  rejects(task(graph({fixed, stage("connect", "Connect", {{"solver", "joint"}})})));

  auto bad = task(graph({current, ik}));
  for (const std::string monitor : {"", "missing", "pose", "ik", "later"}) {
    bad["nodes"][1]["children"]["nodes"][0]["params"]["monitor"] = monitor;
    rejects(bad);
  }
  auto later = current;
  later["id"] = "later";
  bad = task(graph({current, ik, later}));
  bad["nodes"][1]["children"]["nodes"][0]["params"]["monitor"] = "later";
  rejects(bad);
  // Descendants and completed container IDs are addressable after construction.
  auto after = pose;
  after["id"] = "after";
  after["params"]["monitor"] = "serial";
  rebot_bt::parse_native_mtc_spec(encode(task(graph({serial, after}))));
  after["params"]["monitor"] = "current";
  rebot_bt::parse_native_mtc_spec(encode(task(graph({serial, after}))));
  bad = task(graph({current, ik}));
  bad["nodes"][1]["children"]["nodes"][0]["id"] = "current";
  rejects(bad);
  bad = task(graph({current, ik}));
  bad["nodes"][1]["children"] = graph({motion}, false);
  rejects(bad);
  bad["nodes"][1]["children"] = graph({}, false);
  rejects(bad);
  bad = task(graph({current, container("parallel", "Merger", graph({motion, second_fixed}))}));
  rejects(bad);
  bad = task(graph({current, motion}));
  bad["edges"][0]["to"] = "missing";
  rejects(bad);
  bad = task(graph({current, motion}));
  bad["nodes"][1]["params"]["group"] = "invalid";
  rejects(bad);
  for (const auto& change : std::vector<std::pair<std::string, Json>>{
      {"max_solutions", 0}, {"max_solutions", 101}, {"max_solutions", 1.5}, {"max_solutions", true},
      {"min_solution_distance", -.1}, {"min_solution_distance", 10.1}, {"timeout", 0}, {"timeout", 30.1},
      {"eef", ""}, {"ik_frame", ""}, {"group", "invalid"}, {"group", "right_gripper"}}) {
    bad = task(graph({current, ik}));
    bad["nodes"][1]["params"][change.first] = change.second;
    rejects(bad);
  }
  for (const auto& change : std::vector<std::pair<std::string, Json>>{
      {"frame", ""}, {"xyz_m", {10.01, 0, 0}}, {"xyz_m", {true, 0, 0}},
      {"quaternion_xyzw", {0, 0, 0, 0}}, {"quaternion_xyzw", {0, 0, 0, 2}}}) {
    bad = task(graph({current, pose}));
    bad["nodes"][1]["params"][change.first] = change.second;
    rejects(bad);
  }
  for (const double angle : {0., -1., 7.}) {
    bad = task(graph({current, grasp}));
    bad["nodes"][1]["params"]["angle_delta"] = angle;
    rejects(bad);
  }
  for (const std::string operation : {"attach", "detach", "allow_collision", "forbid_collision", "callback"})
    rejects(task(graph({current, stage("scene", "ModifyPlanningScene", {{"operation", operation}, {"object", "part"},
      {"link", ""}, {"links", Json::array()}})})));
  auto excessive_links = Json::array();
  for (unsigned i = 0; i < 101; ++i) excessive_links.push_back("right_tcp");
  rejects(task(graph({current, stage("scene", "ModifyPlanningScene", {{"operation", "allow_collision"}, {"object", "part"},
      {"link", ""}, {"links", excessive_links}})})));

  auto deep = current;
  for (unsigned i = 0; i < 7; ++i) deep = container("depth" + std::to_string(i), "SerialContainer", graph({deep}));
  rebot_bt::parse_native_mtc_spec(encode(task(graph({deep}))));
  rejects(task(graph({container("too_deep", "SerialContainer", graph({deep}))})));
  auto many = graph({current});
  for (unsigned i = 1; i < 48; ++i) {
    auto next = motion;
    next["id"] = "move" + std::to_string(i);
    many["edges"].push_back({{"from", many["nodes"].back()["id"]}, {"to", next["id"]}});
    many["nodes"].push_back(next);
  }
  rebot_bt::parse_native_mtc_spec(encode(task(many)));
  auto nested_many = container("too_many", "SerialContainer", many);
  rejects(task(graph({nested_many})));

  const auto xml = [](const Json& spec, const std::string& operation) {
    return "<root BTCPP_format=\"4\"><BehaviorTree ID=\"task\"><MtcTask name=\"mtc\" operation=\"" + operation +
      "\" mtc_task_spec=\"" + encode(spec) + "\"/></BehaviorTree></root>";
  };
  const auto run = rebot_bt::validate_xml(xml(task(graph({serial})), "run"), "task");
  assert_true(run.contains_native_run && !run.plan_only(), "Nested live-state run classification failed");
  const auto plan = rebot_bt::validate_xml(xml(task(graph({serial})), "plan"), "task");
  assert_true(plan.contains_native_plan && plan.plan_only(), "Nested planning classification failed");
  auto stored = fixed;
  stored["params"]["state"] = "home";
  for (const auto& start : {container("stored", "SerialContainer", graph({stored})), alternatives}) {
    bool rejected = false;
    try { rebot_bt::validate_xml(xml(task(graph({start})), "run"), "task"); }
    catch (const std::exception&) { rejected = true; }
    assert_true(rejected, "Unsafe physical start was accepted");
  }
}
}  // namespace

int main() {
  test_native_spec();
  const auto wrap=[](const std::string& body){return "<root BTCPP_format=\"4\"><BehaviorTree ID=\"task\">"+body+"</BehaviorTree></root>";};
  rebot_bt::validate_xml(wrap(R"(<MoveUntilContact name="probe" arm="left" source="world" destination="MoveUntilContact" operation="plan" mtc_spec="Az0_-9"/>)"),"task");
  rebot_bt::validate_xml(wrap(R"(<ForceControlledMove name="stroke" arm="right" source="printer_right" destination="ForceControlledMove" operation="run" mtc_spec="Az0_-9"/>)"),"task");
  rebot_bt::validate_xml(wrap("<RebotWait name=\"wait\" seconds=\"0.2\"/>"),"task");
  rebot_bt::validate_xml(wrap("<ReplayTrajectory name=\"replay\" trajectory=\"recording-1\" speed=\"0.5\"/>"),"task");
  for(const std::string mode:{"", " gripper_mode=\"preserve\"", " gripper_mode=\"saved\""})
    rebot_bt::validate_xml(wrap("<RebotMoveTo name=\"move\" group=\"left_arm\" state=\"saved\" velocity=\"0.1\" acceleration=\"0.1\""+mode+"/>"),"task");
  rebot_bt::validate_xml(wrap(R"(<GraspModel name="model" operation="load"/>)"),"task");
  rebot_bt::validate_xml(wrap(R"(<GraspDetect name="detect" group="right_arm"/>)"),"task");
  rebot_bt::validate_xml(wrap(R"(<GraspCandidate name="g" group="left_arm" velocity=".1" acceleration=".1"/>)"),"task");
  rebot_bt::validate_xml(wrap(R"(<MtcMerge name="m" left_state="near" right_state="far" velocity=".2" acceleration=".2"/>)"),"task");
  rebot_bt::validate_xml(wrap(R"(<MtcTransfer name="transfer" arm="auto" source="table" destination="scale_pan" operation="plan"/>)"),"task");
  rebot_bt::validate_xml(wrap(R"(<MtcTransfer name="removal" arm="left" source="utm_platen" destination="held_home" operation="plan" vision_backend="graspnet" mtc_spec="Az0_-9"/>)"),"task");
  const auto edited_transfer=[](const std::string& spec) {
    return R"(<MtcTransfer name="transfer" arm="auto" source="table" destination="scale_pan" operation="plan" task_id="task" revision="1" mtc_spec=")"+spec+"\"/>";
  };
  rebot_bt::validate_xml(wrap(edited_transfer("Az0_-9")), "task", true);
  rebot_bt::validate_xml(wrap(edited_transfer(std::string(32768, 'A'))), "task", true);
  for (const std::string arm : {"left", "right"})
    rebot_bt::validate_xml(wrap("<MtcTransfer name=\"weigh\" arm=\""+arm+
      "\" source=\"held\" destination=\"utm_platen\" operation=\"plan\" task_id=\"task\" revision=\"1\" mtc_spec=\"Az0_-9\"/>"), "task", true);
  const auto printer_plan=rebot_bt::validate_xml(wrap(R"(<MtcPrinterPick name="pick" arm="auto" printer="printer_left" operation="plan" task_id="task" revision="2"/>)"),"task",true);
  if(!printer_plan.plan_only() || !printer_plan.contains_transfer_plan)throw std::runtime_error("Expected printer planning via transfer worker");
  for(const std::string backend:{"graspnet", "yolo_foundationpose"})
    rebot_bt::validate_xml(wrap(R"(<MtcPrinterPick name="pick" arm="left" printer="printer_left" operation="plan" vision_backend=")"+backend+"\"/>"),"task");
  const auto printer_run=rebot_bt::validate_xml(wrap(R"(<MtcPrinterPick name="pick" arm="right" printer="printer_right" operation="run" task_id="task" revision="2"/>)"),"task",true);
  if(printer_run.plan_only())throw std::runtime_error("Physical printer pick cannot be classified as plan only");
  const auto vla=[](const std::string& operation,const std::string& model,const std::string& instruction){
    const auto value=Json{{"operation",operation},{"model",model},{"target","local"},
                          {"task_instruction",instruction},{"duration_s",30}}.dump();
    std::string key;
    for(unsigned char byte:value){
      constexpr char hex[]="0123456789abcdef";
      key+=hex[byte>>4]; key+=hex[byte&15];
    }
    return std::string(R"(<VLA name="policy" vla_spec=")")+key+"\"/>";
  };
  rebot_bt::validate_xml(wrap(vla("load","model.safetensors","")), "task");
  rebot_bt::validate_xml(wrap(vla("play","","pick {object}")), "task");
  const std::vector<std::string> invalid={
    vla("load","",""),
    vla("play",""," "),
    vla("run_shell","","anything"),
    R"(<VLA name="policy" vla_spec="zz"/>)",
    R"(<GraspModel name="model" operation="restart"/>)",
    R"(<GraspDetect name="detect" group="both_arms"/>)",
    R"(<GraspCandidate name="g" group="right_arm" velocity=".1" acceleration=".1" mode="pick"/>)",
    R"(<GraspCandidate name="g" group="right_arm" velocity=".1" acceleration=".1" strategy="merge"/>)",
    R"(<GraspCandidate name="g" group="right_arm" velocity="0" acceleration=".1"/>)",
    R"(<MtcMerge name="m" left_state="near" right_state="far" velocity=".2" acceleration=".2" mode="execute"/>)",
    R"(<MtcTransfer name="transfer" arm="auto" source="printer_right" destination="scale_pan" operation="plan"/>)",
    R"(<MtcTransfer name="weigh" arm="auto" source="held" destination="utm_platen" operation="plan" mtc_spec="Az0_-9"/>)",
    R"(<MtcTransfer name="weigh" arm="right" source="held" destination="utm_platen" operation="plan"/>)",
    R"(<MtcTransfer name="weigh" arm="right" source="held" destination="scale_pan" operation="plan" mtc_spec="Az0_-9"/>)",
    R"(<MtcTransfer name="transfer" arm="left" source="utm_platen" destination="held_home" operation="run"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="printer_right" destination="held_home" operation="plan"/>)",
    R"(<MtcPrinterPick name="pick" arm="right" printer="table" operation="plan"/>)",
    R"(<MtcPrinterPick name="pick" arm="right" printer="printer_right" operation="plan" vision_backend="yolo_obb"/>)",
    R"(<MtcPrinterPick name="pick" arm="right" printer="printer_right" operation="plan" vision_backend=""/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="table" destination="scale_pan" operation="plan" vision_backend="graspnet"/>)",
    R"(<MtcPrinterPick name="pick" arm="right" printer="printer_right" operation="plan" mtc_spec=""/>)",
    R"(<MtcPrinterPick name="pick" arm="right" printer="printer_right" operation="plan" destination="held_home"/>)",
    R"(<MtcPrinterPick name="pick" arm="right" printer="printer_right" operation="plan" task_id="task"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="table" destination="table" operation="run"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="table" destination="scale_pan" operation="execute"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="unknown" destination="scale_pan" operation="plan"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="table" destination="scale_pan" operation="plan" task_id="task"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="table" destination="scale_pan" operation="plan" task_id="task" revision="0"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="table" destination="scale_pan" operation="plan" task_id="task" revision="1.0"/>)",
    R"(<MtcTransfer name="transfer" arm="right" source="table" destination="scale_pan" operation="plan" task_id="other" revision="1"/>)",
    edited_transfer(""),
    edited_transfer("Az=9"),
    edited_transfer("Az+/9"),
    edited_transfer("Az 9"),
    edited_transfer("Azé9"),
    edited_transfer(std::string(32769, 'A')),
    "<RebotMoveTo name=\"m\" group=\"left_arm\" state=\"saved\" velocity=\"0.1\" acceleration=\"0.1\" gripper_mode=\"invalid\"/>",
    "<ReplayTrajectory name=\"r\" trajectory=\"../escape\" speed=\"0.5\"/>",
    "<ReplayTrajectory name=\"r\" trajectory=\"recording\" speed=\"1.01\"/>",
    "<ReplayTrajectory name=\"r\" trajectory=\"recording\" speed=\"0.09\"/>",
    "<RebotWait name=\"wait\" seconds=\"nan\"/>",
    "<RebotWait name=\"wait\" seconds=\"{x}\"/>",
    "<RebotWait name=\"wait\" seconds=\"1\" _onSuccess=\"x:=1\"/>",
    "<Script name=\"s\" code=\"x:=1\"/>",
    "<Sequence name=\"seq\"/>",
    "<Repeat name=\"r\" num_cycles=\"-1\"><RebotWait name=\"w\" seconds=\"0\"/></Repeat>",
    "<Sequence name=\"seq\"><RebotWait name=\"same\" seconds=\"0\"/><RebotWait name=\"same\" seconds=\"0\"/></Sequence>",
    "<RebotMoveTo name=\"m\" group=\"both_arms\" state=\"saved\" velocity=\"1.1\" acceleration=\"0.1\"/>"};
  for(const auto& body:invalid) {
    bool rejected=false;
    try { rebot_bt::validate_xml(wrap(body),"task"); } catch(const std::exception&) {rejected=true;}
    if(!rejected) throw std::runtime_error("Accepted unsafe XML: "+body);
  }
  std::cout << "restricted XML validation passed\n";
}
