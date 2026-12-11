#include "rebot_bt_console/mtc_task_spec.hpp"
#include "rebot_bt_console/validation.hpp"
#include <nlohmann/json.hpp>
#include <numeric>
#include <unordered_map>

namespace rebot_bt {
namespace {
using Json = nlohmann::json;

std::string decode_base64url(std::string_view encoded) {
  static constexpr std::string_view alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
  require(!encoded.empty() && encoded.size() <= 32768 && encoded.size() % 4 != 1,
          "Invalid mtc_task_spec; expected unpadded base64url up to 32768 characters");
  std::string decoded;
  decoded.reserve(encoded.size() * 3 / 4);
  unsigned bits = 0;
  unsigned remaining = 0;
  for (const char character : encoded) {
    const auto digit = alphabet.find(character);
    require(digit != alphabet.npos, "Invalid base64url in mtc_task_spec");
    bits = (bits << 6) | static_cast<unsigned>(digit);
    remaining += 6;
    if (remaining >= 8) {
      remaining -= 8;
      decoded.push_back(static_cast<char>((bits >> remaining) & 0xff));
    }
  }
  require((bits & ((1u << remaining) - 1)) == 0, "Invalid base64url tail in mtc_task_spec");
  return decoded;
}

void fields(const Json& value, std::initializer_list<const char*> keys, const std::string& subject) {
  require(value.is_object() && value.size() == keys.size(), "Invalid " + subject + " fields");
  for (const auto key : keys)
    require(value.contains(key), "Missing " + subject + " field: " + key);
}

void motion_fields(const Json& value, std::initializer_list<const char*> keys, const std::string& subject) {
  auto copy = value;
  if (copy.is_object()) copy.erase("group");
  fields(copy, keys, subject);
}

std::string string_field(const Json& value, const char* key) {
  const auto& entry = value.at(key);
  require(entry.is_string(), std::string("Invalid MTC field: ") + key);
  return entry.get<std::string>();
}

std::string name_field(const Json& params, const char* key) {
  static const std::regex pose_pattern("[A-Za-z0-9_][A-Za-z0-9_.-]{0,159}");
  const auto value = string_field(params, key);
  require(std::regex_match(value, pose_pattern), std::string("Invalid MTC ") + key + " name: " + value);
  return value;
}

std::string group_field(const Json& params) {
  const auto value = string_field(params, "group");
  require(value == "left_arm" || value == "right_arm" || value == "both_arms" ||
          value == "left_gripper" || value == "right_gripper", "Invalid MTC group: " + value);
  return value;
}

double numeric_field(const Json& params, const char* key, double low, double high,
                     bool low_open = false, bool integer = false) {
  const auto& entry = params.at(key);
  require(entry.is_number(), std::string("Invalid MTC number: ") + key);
  const auto value = entry.get<double>();
  require(std::isfinite(value) && (low_open ? value > low : value >= low) && value <= high &&
          (!integer || value == std::floor(value)), std::string("Invalid MTC numeric range: ") + key);
  return value;
}

template <size_t N>
std::array<double, N> vector_field(const Json& params, const char* key) {
  const auto& values = params.at(key);
  require(values.is_array() && values.size() == N, std::string("Invalid MTC vector: ") + key);
  std::array<double, N> result;
  for (size_t i = 0; i < N; ++i) {
    require(values[i].is_number(), std::string("Invalid MTC vector component: ") + key);
    result[i] = values[i].get<double>();
    require(std::isfinite(result[i]) && std::abs(result[i]) <= 10., std::string("Invalid MTC vector range: ") + key);
  }
  return result;
}

SceneTarget scene_target(const Json& params) {
  motion_fields(params, {"object", "xyz_m", "quaternion_xyzw", "solver", "keepouts"}, "scene MoveTo");
  require(string_field(params, "solver") == "ompl", "Scene MoveTo requires OMPL");
  SceneTarget target{name_field(params, "object"), vector_field<3>(params, "xyz_m"),
                     vector_field<4>(params, "quaternion_xyzw"), {}};
  const auto& q = target.quaternion_xyzw;
  require(std::abs(std::inner_product(q.begin(), q.end(), q.begin(), 0.) - 1.) <= 1e-5,
          "Scene MoveTo requires a unit quaternion");
  const auto& boxes = params.at("keepouts");
  require(boxes.is_array() && boxes.size() <= 16, "Scene MoveTo supports up to 16 keepout boxes");
  for (const auto& box : boxes) {
    fields(box, {"object", "xyz_m", "size_m"}, "scene keepout");
    SceneKeepout guard{name_field(box, "object"), vector_field<3>(box, "xyz_m"), vector_field<3>(box, "size_m")};
    require(std::all_of(guard.size_m.begin(), guard.size_m.end(), [](double d) { return d > 0.; }),
            "Keepout dimensions must be positive");
    target.keepouts.push_back(std::move(guard));
  }
  return target;
}

void parse_pose(const Json& params, NativeStageSpec& stage) {
  static const std::regex frame_pattern("[A-Za-z0-9_/][A-Za-z0-9_./-]{0,159}");
  stage.pose_frame = string_field(params, "frame");
  require(std::regex_match(stage.pose_frame, frame_pattern), "Invalid MTC pose frame: " + stage.pose_frame);
  stage.xyz_m = vector_field<3>(params, "xyz_m");
  stage.quaternion_xyzw = vector_field<4>(params, "quaternion_xyzw");
  const auto& q = stage.quaternion_xyzw;
  require(std::abs(std::inner_product(q.begin(), q.end(), q.begin(), 0.) - 1.) <= 1e-5,
          "MTC pose requires a unit quaternion");
}

NativeSolver solver_field(const Json& params) {
  const auto solver = string_field(params, "solver");
  require(solver == "joint" || solver == "ompl", "Invalid MTC solver: " + solver);
  return solver == "joint" ? NativeSolver::Joint : NativeSolver::Ompl;
}

NativeStageSpec parse_stage(const Json& node, std::string& vision_backend) {
  const auto type = string_field(node, "type");
  NativeStageSpec stage;
  stage.id = string_field(node, "id");
  stage.name = string_field(node, "name");
  // JSON parsing already checked UTF-8 validity. Count Unicode characters and
  // reject the C0 and C1 control code points used for non-printable text.
  const auto length = std::count_if(stage.name.begin(), stage.name.end(), [](unsigned char c) {
    return (c & 0xc0) != 0x80;
  });
  const auto control = std::find_if(stage.name.begin(), stage.name.end(), [](unsigned char c) {
    return c < 32 || c == 127;
  });
  bool has_c1_control = false;
  for (size_t i = 0; i + 1 < stage.name.size(); ++i) {
    const auto next = static_cast<unsigned char>(stage.name[i + 1]);
    if (static_cast<unsigned char>(stage.name[i]) == 0xc2 && next >= 0x80 && next <= 0x9f) {
      has_c1_control = true;
      break;
    }
  }
  require(length <= 160 && stage.name.find_first_not_of(' ') != std::string::npos &&
          control == stage.name.end() && !has_c1_control, "Invalid MTC stage name");
  const auto& params = node.at("params");
  if (type == "FixedState") {
    fields(params, {"state"}, type);
    stage.kind = NativeStageKind::FixedState;
    stage.target = name_field(params, "state");
  } else if (type == "MoveTo") {
    stage.kind = NativeStageKind::MoveTo;
    if (params.contains("group")) stage.group = group_field(params);
    if (params.contains("object")) {
      stage.scene_target = scene_target(params);
      stage.solver = NativeSolver::Ompl;
    } else if (params.contains("backend")) {
      motion_fields(params, {"backend", "target", "solver"}, type);
      const auto backend = string_field(params, "backend");
      const auto target = string_field(params, "target");
      const auto solver = string_field(params, "solver");
      require(backend == "graspnet" || backend == "yolo_obb" || backend == "yolo_foundationpose", "Invalid MoveTo vision backend: " + backend);
      require(target == "pregrasp" || target == "grasp", "Invalid MoveTo visual target: " + target);
      require(solver == "ompl" || solver == "cartesian", "Invalid MoveTo visual solver: " + solver);
      require(vision_backend.empty() || vision_backend == backend, "MTC task requires one vision backend");
      vision_backend = backend;
      stage.visual_target = target == "pregrasp" ? NativeVisualTarget::Pregrasp : NativeVisualTarget::Grasp;
      stage.solver = solver == "cartesian" ? NativeSolver::Cartesian : NativeSolver::Ompl;
    } else {
      motion_fields(params, {"pose", "solver"}, type);
      stage.target = name_field(params, "pose");
      stage.solver = solver_field(params);
    }
  } else if (type == "MoveRelative") {
    motion_fields(params, {"frame", "axis", "distance_m"}, type);
    stage.kind = NativeStageKind::MoveRelative;
    if (params.contains("group")) stage.group = group_field(params);
    const auto frame = string_field(params, "frame");
    const auto axis = string_field(params, "axis");
    require(frame == "world" || frame == "tool", "Invalid MoveRelative frame: " + frame);
    require(axis == "x" || axis == "y" || axis == "z", "Invalid MoveRelative axis: " + axis);
    require(params.at("distance_m").is_number(), "MoveRelative distance must be a finite nonzero number");
    stage.frame = frame == "world" ? NativeFrame::World : NativeFrame::Tool;
    stage.axis = axis[0];
    stage.distance = params.at("distance_m").get<double>();
    require(std::isfinite(stage.distance) && stage.distance != 0. && std::abs(stage.distance) <= 10.,
            "MoveRelative distance must be finite, nonzero and at most 10 m in magnitude");
  } else if (type == "Connect") {
    motion_fields(params, {"solver"}, type);
    stage.kind = NativeStageKind::Connect;
    if (params.contains("group")) stage.group = group_field(params);
    stage.solver = solver_field(params);
  } else if (type == "CurrentState") {
    fields(params, {}, type);
    stage.kind = NativeStageKind::CurrentState;
  } else if (type == "GeneratePose" || type == "GeneratePlacePose") {
    if (type == "GeneratePose") {
      fields(params, {"frame", "xyz_m", "quaternion_xyzw", "monitor"}, type);
      stage.kind = NativeStageKind::GeneratePose;
    } else {
      fields(params, {"object", "frame", "xyz_m", "quaternion_xyzw", "monitor"}, type);
      stage.kind = NativeStageKind::GeneratePlacePose;
      stage.object = name_field(params, "object");
    }
    parse_pose(params, stage);
    stage.monitor = string_field(params, "monitor");
    require(identifier(stage.monitor), "Pose generator requires a monitored stage ID");
  } else if (type == "GenerateGraspPose") {
    fields(params, {"object", "eef", "pregrasp", "grasp", "angle_delta", "monitor"}, type);
    stage.kind = NativeStageKind::GenerateGraspPose;
    stage.object = name_field(params, "object");
    stage.eef = name_field(params, "eef");
    stage.pregrasp = name_field(params, "pregrasp");
    stage.grasp = name_field(params, "grasp");
    stage.angle_delta = numeric_field(params, "angle_delta", 0., 2. * std::acos(-1.), true);
    stage.monitor = string_field(params, "monitor");
    require(identifier(stage.monitor), "Pose generator requires a monitored stage ID");
  } else if (type == "ComputeIK") {
    fields(params, {"group", "eef", "ik_frame", "max_solutions", "min_solution_distance", "timeout"}, type);
    stage.kind = NativeStageKind::ComputeIK;
    stage.group = group_field(params);
    require(stage.group == "left_arm" || stage.group == "right_arm" || stage.group == "both_arms",
            "ComputeIK requires an arm group");
    stage.eef = name_field(params, "eef");
    stage.ik_frame = name_field(params, "ik_frame");
    stage.max_solutions = static_cast<unsigned>(numeric_field(params, "max_solutions", 1., 100., false, true));
    stage.min_solution_distance = numeric_field(params, "min_solution_distance", 0., 10.);
    stage.timeout = numeric_field(params, "timeout", 0., 30., true);
  } else if (type == "ModifyPlanningScene") {
    fields(params, {"operation", "object", "link", "links"}, type);
    stage.kind = NativeStageKind::ModifyPlanningScene;
    stage.operation = string_field(params, "operation");
    require(stage.operation == "attach" || stage.operation == "detach" || stage.operation == "allow_collision" ||
            stage.operation == "forbid_collision", "Invalid planning scene operation: " + stage.operation);
    stage.object = name_field(params, "object");
    stage.link = string_field(params, "link");
    if (!stage.link.empty()) stage.link = name_field(params, "link");
    const auto& links = params.at("links");
    require(links.is_array() && links.size() <= 100, "Planning scene supports up to 100 explicit links");
    for (const auto& link : links) stage.links.push_back(name_field(Json{{"link", link}}, "link"));
    if (stage.operation == "attach" || stage.operation == "detach")
      require(!stage.link.empty(), "Attach/detach requires a link");
    else require(!stage.links.empty(), "Collision modification requires explicit links");
  } else if (type == "SerialContainer" || type == "Alternatives" || type == "Fallbacks" || type == "Merger") {
    fields(params, {}, type);
    if (type == "SerialContainer") stage.kind = NativeStageKind::SerialContainer;
    else if (type == "Alternatives") stage.kind = NativeStageKind::Alternatives;
    else if (type == "Fallbacks") stage.kind = NativeStageKind::Fallbacks;
    else stage.kind = NativeStageKind::Merger;
  } else {
    throw std::invalid_argument("Unsupported MTC stage: " + type);
  }
  return stage;
}

void validate_stage_interfaces(const std::vector<NativeStageSpec>& stages) {
  // Generators send states in both directions. Propagators can carry a state to
  // the next connector; a connector consumes one state from each side.
  bool has_generator = false;
  bool needs_generator = false;
  for (const auto& stage : stages) {
    if (stage.kind == NativeStageKind::FixedState) {
      require(!has_generator || needs_generator, "FixedState generators need a Connect stage between them");
      has_generator = true;
      needs_generator = false;
    } else if (stage.kind == NativeStageKind::Connect) {
      require(has_generator && !needs_generator, "Connect requires a FixedState on each side");
      needs_generator = true;
    }
  }
  require(has_generator, "MTC task needs a FixedState stage");
  require(!needs_generator, "Connect requires a FixedState on each side");
}

bool has_children(NativeStageKind kind) {
  return kind == NativeStageKind::SerialContainer || kind == NativeStageKind::Alternatives ||
         kind == NativeStageKind::Fallbacks || kind == NativeStageKind::Merger || kind == NativeStageKind::ComputeIK;
}

bool is_pose_generator(NativeStageKind kind) {
  return kind == NativeStageKind::GeneratePose || kind == NativeStageKind::GenerateGraspPose ||
         kind == NativeStageKind::GeneratePlacePose;
}

std::vector<NativeStageSpec> parse_graph(const Json& graph, bool serial, size_t depth, size_t& count,
                                       std::set<std::string>& ids, std::string& vision_backend) {
  require(depth <= 8, "MTC nesting limit exceeded");
  const auto& nodes = graph.at("nodes");
  const auto& edges = graph.at("edges");
  require(nodes.is_array() && !nodes.empty(), "MTC graph requires at least one stage");
  require(edges.is_array() && (serial ? edges.size() == nodes.size() - 1 : edges.empty()),
          serial ? "MTC stages must form one directed path" : "Parallel/wrapper children cannot have edges");
  std::vector<NativeStageSpec> stages;
  std::unordered_map<std::string, size_t> indices;
  for (const auto& node : nodes) {
    require(++count <= 48, "MTC total stage limit exceeded");
    const auto id = string_field(node, "id");
    require(identifier(id) && ids.insert(id).second,
            "Invalid or duplicate MTC stage ID: " + id);
    auto stage = parse_stage(node, vision_backend);
    if (has_children(stage.kind)) {
      fields(node, {"id", "type", "name", "params", "children"}, "MTC container/wrapper");
      const auto& children = node.at("children");
      fields(children, {"nodes", "edges"}, "MTC child graph");
      stage.children = parse_graph(children, stage.kind == NativeStageKind::SerialContainer,
                                   depth + 1, count, ids, vision_backend);
      if (stage.kind == NativeStageKind::ComputeIK)
        require(stage.children.size() == 1 && is_pose_generator(stage.children.front().kind),
                "ComputeIK requires exactly one pose generator child");
    } else fields(node, {"id", "type", "name", "params"}, "MTC stage");
    indices.emplace(id, stages.size());
    stages.push_back(std::move(stage));
  }
  if (!serial) return stages;
  std::unordered_map<std::string, std::string> successor;
  std::set<std::string> incoming;
  for (const auto& edge : edges) {
    fields(edge, {"from", "to"}, "MTC edge");
    const auto from = string_field(edge, "from");
    const auto to = string_field(edge, "to");
    require(from != to && indices.count(from) && indices.count(to), "Invalid MTC edge endpoints");
    require(successor.emplace(from, to).second && incoming.insert(to).second, "MTC stages must form one directed path");
  }
  const auto first = std::find_if(indices.begin(), indices.end(), [&incoming](const auto& stage) {
    return !incoming.count(stage.first);
  });
  require(first != indices.end(), "MTC stages must form one directed path");
  std::vector<NativeStageSpec> ordered;
  std::set<std::string> visited;
  auto id = first->first;
  for (;;) {
    require(visited.insert(id).second, "MTC stages must form one directed path");
    ordered.push_back(std::move(stages.at(indices.at(id))));
    const auto next = successor.find(id);
    if (next == successor.end()) break;
    id = next->second;
  }
  require(ordered.size() == stages.size(), "MTC stages must form one directed path");
  return ordered;
}

void validate_monitors(const std::vector<NativeStageSpec>& stages, std::set<std::string>& constructed) {
  for (const auto& stage : stages) {
    // Runtime constructs descendants before their owning wrapper/container.
    // The owner itself, later branches and self references are unavailable.
    validate_monitors(stage.children, constructed);
    if (is_pose_generator(stage.kind))
      require(constructed.count(stage.monitor), "Monitor must reference an earlier constructed stage: " + stage.monitor);
    constructed.insert(stage.id);
  }
}
}  // namespace

NativeMtcSpec parse_native_mtc_spec(std::string_view encoded) {
  const auto spec = Json::parse(decode_base64url(encoded));
  fields(spec, {"group", "nodes", "edges"}, "MTC task");
  NativeMtcSpec result;
  result.group = string_field(spec, "group");
  require(result.group == "left_arm" || result.group == "right_arm" || result.group == "both_arms",
          "Invalid MTC task group");
  size_t count = 0;
  std::set<std::string> ids;
  result.stages = parse_graph(spec, true, 1, count, ids, result.vision_backend);
  std::set<std::string> constructed;
  validate_monitors(result.stages, constructed);
  const bool legacy = std::all_of(result.stages.begin(), result.stages.end(), [](const auto& stage) {
    return stage.kind == NativeStageKind::FixedState || stage.kind == NativeStageKind::MoveTo ||
           stage.kind == NativeStageKind::MoveRelative || stage.kind == NativeStageKind::Connect;
  });
  // Retain established error behavior for old flat tasks. MTC itself resolves
  // directional interfaces for generators, wrappers and nested containers.
  if (legacy) validate_stage_interfaces(result.stages);
  return result;
}

bool native_starts_with_current(const std::vector<NativeStageSpec>& stages) {
  if (stages.empty()) return false;
  const auto& first = stages.front();
  if (first.kind == NativeStageKind::SerialContainer) return native_starts_with_current(first.children);
  return first.kind == NativeStageKind::CurrentState ||
         (first.kind == NativeStageKind::FixedState && first.target == "current");
}
}  // namespace rebot_bt
