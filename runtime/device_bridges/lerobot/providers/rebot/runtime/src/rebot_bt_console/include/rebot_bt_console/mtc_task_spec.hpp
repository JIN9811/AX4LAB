#pragma once
#include <array>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace rebot_bt {
enum class NativeStageKind {
  FixedState, MoveTo, MoveRelative, Connect, CurrentState, GeneratePose,
  GenerateGraspPose, GeneratePlacePose, ComputeIK, ModifyPlanningScene,
  SerialContainer, Alternatives, Fallbacks, Merger
};
enum class NativeSolver { Joint, Ompl, Cartesian };
enum class NativeFrame { World, Tool };
enum class NativeVisualTarget { Pregrasp, Grasp };

struct SceneKeepout {
  std::string object;
  std::array<double, 3> xyz_m, size_m;
};

struct SceneTarget {
  std::string object;
  std::array<double, 3> xyz_m;
  std::array<double, 4> quaternion_xyzw;
  std::vector<SceneKeepout> keepouts;
};

struct NativeStageSpec {
  NativeStageKind kind;
  std::string id;
  std::string name;
  // Empty motion group inherits the enclosing task/container group.
  std::string group;
  std::string target;
  std::optional<NativeVisualTarget> visual_target;
  std::optional<SceneTarget> scene_target;
  NativeSolver solver = NativeSolver::Joint;
  NativeFrame frame = NativeFrame::World;
  char axis = 'x';
  double distance = 0.;
  std::vector<NativeStageSpec> children;
  std::string pose_frame;
  std::array<double, 3> xyz_m{};
  std::array<double, 4> quaternion_xyzw{0., 0., 0., 1.};
  std::string monitor;
  std::string object;
  std::string eef;
  std::string pregrasp;
  std::string grasp;
  double angle_delta = 0.5235987755982988;
  std::string ik_frame;
  unsigned max_solutions = 8;
  double min_solution_distance = 0.;
  double timeout = 1.;
  std::string operation;
  std::string link;
  std::vector<std::string> links;
};

struct NativeMtcSpec {
  std::string group;
  std::string vision_backend;
  std::vector<NativeStageSpec> stages;
};

// Decode the restricted BT port and order stages by their validated edges.
NativeMtcSpec parse_native_mtc_spec(std::string_view encoded);
// Physical execution must derive its first state from the live robot, including
// when the authored path starts with one or more serial containers.
bool native_starts_with_current(const std::vector<NativeStageSpec>& stages);
}  // namespace rebot_bt
