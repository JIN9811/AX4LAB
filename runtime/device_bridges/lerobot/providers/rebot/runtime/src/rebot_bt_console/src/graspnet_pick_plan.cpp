// Plan for the one-shot pick and transfer worker. Only the worker owns physical execution.
#include "rebot_bt_console/arm_path.hpp"
#include "rebot_bt_console/grasp_candidate.hpp"
#include "rebot_bt_console/gripper_planner.hpp"
#include "rebot_bt_console/planning_scene_factory.hpp"
#include "rebot_bt_console/motion_scene_key.hpp"
#include "rebot_bt_console/pick_worker_request.hpp"
#include "rebot_bt_console/live_scene_snapshot.hpp"
#include "rebot_bt_console/idle_memory.hpp"
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/trajectory_processing/time_optimal_trajectory_generation.hpp>
#include <moveit/task_constructor/task.h>
#include <moveit/task_constructor/container.h>
#include <moveit/task_constructor/introspection.h>
#include <moveit/task_constructor/solvers/cartesian_path.h>
#include <moveit/task_constructor/solvers/pipeline_planner.h>
#include <moveit/task_constructor/stages/fixed_state.h>
#include <moveit/task_constructor/stages/move_relative.h>
#include <moveit/task_constructor/stages/move_to.h>
#include <moveit/task_constructor/stages/modify_planning_scene.h>
#include <moveit_task_constructor_msgs/msg/solution.hpp>
#include <rclcpp/parameter_client.hpp>
#include <rclcpp/serialization.hpp>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <future>
#include <iostream>
#include <iomanip>
#include <limits>
#include <optional>
#include <set>
#include <string_view>

namespace mtc = moveit::task_constructor;
namespace fs = std::filesystem;
using rebot_bt::require;
using Json = nlohmann::json;

constexpr char specimen[] = "grasp_search_specimen";
using PlanningClock = std::chrono::steady_clock;

// The request-specific solver properties stay isolated while the expensive
// plugin instances and robot collision geometry remain resident.
class PickPipeline final : public mtc::solvers::PipelinePlanner {
public:
  using PipelinePlanner::PipelinePlanner;
  std::shared_ptr<PickPipeline> for_request(const rclcpp::Node::SharedPtr& node,
                                             const std::string& planner_id) const {
    auto result = std::make_shared<PickPipeline>(node, "ompl", planner_id);
    result->planning_pipelines_ = planning_pipelines_;
    return result;
  }
};

struct PickPlanningContext {
  PickPlanningContext(const rclcpp::Node::SharedPtr& node, bool preload)
    : loader(node, "robot_description"), model(loader.getModel()), scenes(checked_model(model)),
      pipeline(node, "ompl", "RRTConnect") {
    std::vector<std::string> adapters;
    if (node->get_parameter("ompl.response_adapters", adapters)) {
      adapters.erase(std::remove(adapters.begin(), adapters.end(),
          "default_planning_response_adapters/DisplayMotionPath"), adapters.end());
      node->set_parameter(rclcpp::Parameter("ompl.response_adapters", adapters));
    }
    if (preload) pipeline.init(model);
  }

  robot_model_loader::RobotModelLoader loader;
  moveit::core::RobotModelConstPtr model;
  rebot_bt::PlanningSceneFactory scenes;
  PickPipeline pipeline;

private:
  static const moveit::core::RobotModelConstPtr& checked_model(const moveit::core::RobotModelConstPtr& model) {
    require(static_cast<bool>(model), "Current MoveIt robot model could not be loaded");
    return model;
  }
};

struct TransferMotionCache {
  struct Entry {
    planning_scene::PlanningScenePtr end;
    robot_trajectory::RobotTrajectoryConstPtr path;
    double cost;
  };
  std::map<std::string, Entry> entries;
  size_t hits = 0;
  std::map<std::string, size_t> hits_by_target;
  rebot_bt::MotionSceneKey keys;
};

void validate_retimed_motion(const planning_scene::PlanningSceneConstPtr& scene,
                            const mtc::SubTrajectory& result) {
  const auto& trajectory = result.trajectory();
  require(trajectory && trajectory->getWayPointCount() >= 2, "Transfer stage has no motion");
  moveit_msgs::msg::RobotTrajectory msg;
  trajectory->getRobotTrajectoryMsg(msg);
  const std::atomic_bool stop{false};
  rebot_bt::validate_arm_path(scene->diff(), msg.joint_trajectory, trajectory->getGroupName(), stop);
}

// Reject an invalid retimed segment within its candidate branch so MTC can
// try the next complete route. The incoming scene has the stage's actual
// finger configuration and specimen attachment (or world collision object).
class CheckedTransferMove final : public mtc::stages::MoveTo {
public:
  using MoveTo::MoveTo;
  void setDeadline(const PlanningClock::time_point* deadline) { deadline_ = deadline; }
  void setStartContactTolerance(double tolerance) { start_contact_tolerance_ = tolerance; }
  void preferIncoming(bool value) { incoming_first_ = value; }
  void setCache(TransferMotionCache* cache, std::string goal, std::string target) {
    cache_ = cache; cache_goal_ = std::move(goal); cache_target_ = std::move(target);
  }
  void setSeededGoal(const geometry_msgs::msg::PoseStamped& pose, const std::string& tcp,
                     std::map<std::string, double> seed, bool use_start_seed) {
    seeded_goal_.emplace(SeededGoal{pose, tcp, std::move(seed), use_start_seed});
    restrictDirection(FORWARD);
  }

protected:
  bool compute(const mtc::InterfaceState& start, planning_scene::PlanningScenePtr& end,
               mtc::SubTrajectory& result, mtc::Interface::Direction direction) override {
    const auto key = cache_ && direction == mtc::Interface::FORWARD ? cacheKey(start) : std::string{};
    if (!key.empty()) {
      const auto cached = cache_->entries.find(key);
      if (cached != cache_->entries.end()) {
        end = cached->second.end->diff();
        result.setTrajectory(std::make_shared<robot_trajectory::RobotTrajectory>(*cached->second.path, true));
        result.setCost(cached->second.cost);
        ++cache_->hits;
        ++cache_->hits_by_target[cache_target_];
        return true;
      }
    }
    const bool goal_found = !seeded_goal_ || (remainingTime() > 0. && resolveSeededGoal(start));
    const auto remaining = remainingTime();
    if (remaining <= 0. || !goal_found) {
      end = start.scene()->diff();
      result.markAsFailure(remaining <= 0. ? "Transfer planning deadline reached" : "No collision-free seeded IK");
      return true;
    }
    // Native Alternatives checks all children before Task checks its timeout.
    if (deadline_) setTimeout(std::min(timeout(), remaining));
    const bool planned = MoveTo::compute(start, end, result, direction);
    if ((!planned || result.isFailure()) &&
        !(start_contact_tolerance_ > 0. && planSeparated(start, end, result))) return planned;
    if (result.isFailure()) return true;
    try {
      const auto& scene = direction == mtc::Interface::FORWARD ? start.scene() : end;
      validate_retimed_motion(scene, result);
    } catch (const std::exception& e) {
      result.markAsFailure(e.what());
    }
    if (!key.empty() && !result.isFailure())
      cache_->entries.emplace(key, TransferMotionCache::Entry{end->diff(), result.trajectory(), result.cost()});
    return true;
  }

private:
  struct SeededGoal {
    geometry_msgs::msg::PoseStamped pose;
    std::string tcp;
    std::map<std::string, double> seed;
    bool use_start_seed;
  };

  double remainingTime() const {
    if (!deadline_) return std::numeric_limits<double>::infinity();
    return std::chrono::duration<double>(*deadline_ - PlanningClock::now()).count();
  }

  std::string cacheKey(const mtc::InterfaceState& start) const {
    // Request-local: the model, static workcell and solver settings are fixed.
    // Compare joints, attachment, specimen and collision permissions exactly.
    moveit_msgs::msg::PlanningScene scene;
    start.scene()->getPlanningSceneMsg(scene);
    // Canonical metadata plus exact mesh identities avoids copying megabytes
    // of unchanged tool vertices into every successful path's lookup key.
    return cache_->keys.make(cache_goal_, std::move(scene));
  }

  bool resolveSeededGoal(const mtc::InterfaceState& start) {
    const auto& goal = *seeded_goal_;
    const auto& scene = start.scene();
    const auto* group = scene->getRobotModel()->getJointModelGroup(properties().get<std::string>("group"));
    Eigen::Isometry3d pose;
    if (!getPoseGoal(goal.pose, scene->diff(), pose)) return false;
    const auto valid = [&scene](moveit::core::RobotState* state, const moveit::core::JointModelGroup* arm,
                                const double* values) {
      state->setJointGroupPositions(arm, values);
      state->update();
      return state->satisfiesBounds(arm) && !scene->isStateColliding(*state, arm->getName());
    };
    const auto& incoming = scene->getCurrentState();
    auto target = incoming;
    const auto solve = [&] {
      const auto time = std::min(.18, remainingTime());
      return time > 0. && target.satisfiesBounds(group) &&
             target.setFromIK(group, pose, goal.tcp, time, valid);
    };
    bool found = incoming_first_ && solve();
    if (!found) {
      target = incoming;
      for (const auto& [joint, value] : goal.seed) target.setVariablePosition(joint, value);
      found = solve();
    }
    if (!found) {
      if (!goal.use_start_seed) return false;
      target = incoming;
      if (!solve()) return false;
    }
    std::map<std::string, double> joints;
    for (const auto& joint : group->getVariableNames()) joints.emplace(joint, target.getVariablePosition(joint));
    setGoal(joints);
    return true;
  }

  using ContactPair = std::pair<std::string, std::string>;
  static std::optional<double> foldedDepth(const planning_scene::PlanningScene& scene,
                                           const moveit::core::RobotState& state, const ContactPair& pair) {
    collision_detection::CollisionRequest request;
    request.contacts = true;
    request.max_contacts = request.max_contacts_per_pair = 10000;
    collision_detection::CollisionResult result;
    scene.checkCollision(request, result, state);
    if (!result.collision && result.contacts.empty()) return 0.;
    if (result.contact_count >= request.max_contacts || result.contacts.size() != 1) return {};
    const auto& [links, points] = *result.contacts.begin();
    if ((links != pair && links != ContactPair{pair.second, pair.first}) || points.empty()) return {};
    double depth = 0.;
    for (const auto& point : points) {
      if (!std::isfinite(point.depth) || point.depth < 0.) return {};
      depth = std::max(depth, point.depth);
    }
    return depth;
  }

  bool planSeparated(const mtc::InterfaceState& start, planning_scene::PlanningScenePtr& end,
                     mtc::SubTrajectory& result) {
    // Reuse the standard planner and its response guards for the short move.
    // The independent check exposes both normally masked folded-home pairs.
    auto checked = start.scene()->diff();
    auto& collisions = checked->getAllowedCollisionMatrixNonConst();
    for (const std::string side : {"left", "right"})
      collisions.setEntry(side + "_link2", side + "_link5", false);
    const auto& initial = start.scene()->getCurrentState();
    if (initial.hasAttachedBody(specimen)) return false;
    const auto& group = properties().get<std::string>("group");
    const auto* arm = initial.getRobotModel()->getJointModelGroup(group);
    const auto side = group.substr(0, group.size() - 4);
    const ContactPair pair{side + "_link2", side + "_link5"};
    const auto baseline = foldedDepth(*checked, initial, pair);
    if (!baseline || *baseline <= 0. || *baseline > start_contact_tolerance_) return false;
    const auto joint = side + "_joint4";
    auto waypoint = start.scene()->diff();
    for (const auto delta : {.020, -.020}) {
      auto& target = waypoint->getCurrentStateNonConst();
      target.setVariablePosition(joint, initial.getVariablePosition(joint) + delta);
      target.update();
      if (!target.satisfiesBounds(arm) || checked->isStateColliding(target)) continue;
      const auto remaining = std::min(timeout(), remainingTime());
      if (remaining <= 0.) return false;
      robot_trajectory::RobotTrajectoryPtr prefix;
      if (!planner_->plan(start.scene(), waypoint, arm, remaining, prefix) || !prefix ||
          prefix->getGroup() != arm || prefix->getWayPointCount() < 2) continue;

      const auto& names = arm->getVariableNames();
      const auto same = [&](const auto& first, const auto& second) {
        return std::all_of(names.begin(), names.end(), [&](const auto& name) {
          return std::abs(first.getVariablePosition(name) - second.getVariablePosition(name)) <= 1e-6;
        });
      };
      if (!same(initial, prefix->getFirstWayPoint()) ||
          !validSeparation(*checked, *prefix, pair, *baseline)) continue;
      auto separated = start.scene()->diff();
      separated->setCurrentState(prefix->getLastWayPoint());
      const auto suffix_time = std::min(timeout(), remainingTime());
      if (suffix_time <= 0.) return false;
      setTimeout(suffix_time);
      mtc::SubTrajectory suffix;
      planning_scene::PlanningScenePtr goal;
      if (!MoveTo::compute(mtc::InterfaceState(separated), goal, suffix, mtc::Interface::FORWARD) ||
          suffix.isFailure() || !suffix.trajectory() || suffix.trajectory()->getWayPointCount() < 2) continue;
      const auto& approach = *suffix.trajectory();
      if (!same(prefix->getLastWayPoint(), approach.getFirstWayPoint())) continue;
      prefix->append(approach, approach.getWayPointDurationFromPrevious(1), 1);
      suffix.setTrajectory(prefix);
      suffix.setComment("Pregrasp via checked separation from folded start");
      result = std::move(suffix);
      end = std::move(goal);
      return true;
    }
    return false;
  }

  bool validSeparation(const planning_scene::PlanningScene& scene, const robot_trajectory::RobotTrajectory& path,
                       const ContactPair& pair, double baseline) const {
    const auto& initial = path.getFirstWayPoint();
    const auto* arm = path.getGroup();
    auto sample = initial;
    bool cleared = false;
    for (size_t i = 1; i < path.getWayPointCount(); ++i) {
      const auto& first = path.getWayPoint(i - 1);
      const auto& last = path.getWayPoint(i);
      double span = 0.;
      for (const auto& name : arm->getVariableNames()) {
        const auto q = last.getVariablePosition(name);
        if (!std::isfinite(q) || std::abs(q - initial.getVariablePosition(name)) > .025) return false;
        span = std::max(span, std::abs(q - first.getVariablePosition(name)));
      }
      const auto steps = std::max<size_t>(1, std::ceil(span / .002));
      for (size_t step = 1; step <= steps; ++step) {
        first.interpolate(last, static_cast<double>(step) / steps, sample, arm);
        sample.update();
        const auto depth = foldedDepth(scene, sample, pair);
        if (!depth || *depth > (cleared ? 0. : baseline + 1e-9)) return false;
        cleared = *depth == 0.;
      }
    }
    return cleared && !scene.isStateColliding(path.getLastWayPoint());
  }

  const PlanningClock::time_point* deadline_ = nullptr;
  double start_contact_tolerance_ = 0.;
  std::optional<SeededGoal> seeded_goal_;
  bool incoming_first_ = false;
  TransferMotionCache* cache_ = nullptr;
  std::string cache_goal_, cache_target_;
};

class PrinterRelative final : public mtc::stages::MoveRelative {
public:
  PrinterRelative(const std::string& name, const mtc::solvers::PlannerInterfacePtr& planner,
                  const std::string& side, const Eigen::Vector3d& direction,
                  const PlanningClock::time_point& deadline, std::optional<double> exit_plane = {})
    : MoveRelative(name, planner), tcp_(side + "_tcp"), direction_(direction),
      deadline_(deadline), exit_plane_(exit_plane) {
    setGroup(side + "_arm");
    setIKFrame(tcp_);
    restrictDirection(FORWARD);
    geometry_msgs::msg::Vector3Stamped translation;
    translation.header.frame_id = "world";
    translation.vector.x = direction.x();
    translation.vector.y = direction.y();
    translation.vector.z = direction.z();
    setDirection(translation);
  }

protected:
  bool compute(const mtc::InterfaceState& start, planning_scene::PlanningScenePtr& end,
               mtc::SubTrajectory& result, mtc::Interface::Direction direction) override {
    try {
      const auto remaining = std::chrono::duration<double>(deadline_ - PlanningClock::now()).count();
      require(remaining > 0., "Printer pick planning deadline reached");
      const auto* held = start.scene()->getCurrentState().getAttachedBody(specimen);
      require(held && held->getAttachedLinkName() == tcp_, "Missing specimen on selected TCP");
      setTimeout(std::min(5., remaining));
      const double distance = exit_plane_ ? std::max(.01, *exit_plane_ - projection(*start.scene())) : .05;
      setMinMaxDistance(distance - .0001, distance);
      const bool planned = MoveRelative::compute(start, end, result, direction);
      if (!planned || result.isFailure()) return planned;
      validate_retimed_motion(start.scene(), result);
      if (exit_plane_) require(projection(*end) >= *exit_plane_ - .0001, "TCP did not reach printer exit plane");
    } catch (const std::exception& e) {
      if (!end) end = start.scene()->diff();
      result.markAsFailure(e.what());
    }
    return true;
  }

private:
  double projection(const planning_scene::PlanningScene& scene) const {
    const auto& tcp_pose = scene.getCurrentState().getGlobalLinkTransform(tcp_);
    const auto world_tcp = scene.getFrameTransform("world").inverse() * tcp_pose.translation();
    return direction_.dot(world_tcp);
  }

  const std::string tcp_;
  const Eigen::Vector3d direction_;
  const PlanningClock::time_point& deadline_;
  const std::optional<double> exit_plane_;
};

using StageSolutions = std::map<const mtc::Stage*, const mtc::SolutionBase*>;

// An execution boundary, not a sensor read during planning. The worker reads
// the instrument after it executes the preceding trajectory and scene actions.
class ReadMeasurement final : public mtc::PropagatingForward {
public:
  ReadMeasurement(const std::string& name, double timeout) : PropagatingForward(name), timeout_s(timeout) {}
  void computeForward(const mtc::InterfaceState& from) override {
    mtc::InterfaceState to(from.scene()->diff());
    forwardProperties(from, to);
    mtc::SubTrajectory boundary;
    boundary.setCost(0.);
    sendForward(from, std::move(to), std::move(boundary));
  }
  const double timeout_s;
};

void collect_transfer_solution(const mtc::SolutionBase& solution, const std::string& group,
                               std::vector<const mtc::SubTrajectory*>& paths, StageSolutions& solutions) {
  solutions.emplace(solution.creator(), &solution);
  if (const auto* sequence = dynamic_cast<const mtc::SolutionSequence*>(&solution)) {
    for (const auto* child : sequence->solutions()) collect_transfer_solution(*child, group, paths, solutions);
  } else if (const auto* wrapped = dynamic_cast<const mtc::WrappedSolution*>(&solution)) {
    collect_transfer_solution(*wrapped->wrapped(), group, paths, solutions);
  } else if (const auto* path = dynamic_cast<const mtc::SubTrajectory*>(&solution)) {
    if (path->trajectory() && path->trajectory()->getGroupName() == group) paths.push_back(path);
  }
}

class TransferGraph {
public:
  void label(const mtc::Stage& stage, const std::string& id, const std::string& solver = {},
             const std::string& phase = {}, const std::string& target = {}) {
    labels_.emplace(&stage, Label{id, solver, phase, target});
  }

  const std::string& target(const mtc::Stage& stage) const { return labels_.at(&stage).target; }

  Json describe(const mtc::Task& task, const mtc::Stage& branch) const {
    return describe(task, branch, nullptr, {});
  }

  Json solved(mtc::Task& task, const mtc::Stage& branch, const StageSolutions& solutions,
              const std::string& arm, int candidate) const {
    auto graph = describe(task, branch, &task.introspection(), solutions);
    graph["arm"] = arm;
    graph["candidate"] = candidate;
    return graph;
  }

private:
  struct Label {
    std::string id;
    std::string solver;
    std::string phase;
    std::string target;
  };

  static const char* type(const mtc::Stage& stage, bool root) {
    if (root) return "Task";
    if (dynamic_cast<const mtc::stages::FixedState*>(&stage)) return "FixedState";
    if (dynamic_cast<const mtc::Fallbacks*>(&stage)) return "Fallbacks";
    if (dynamic_cast<const mtc::Alternatives*>(&stage)) return "Alternatives";
    if (dynamic_cast<const mtc::SerialContainer*>(&stage)) return "SerialContainer";
    if (dynamic_cast<const mtc::stages::MoveRelative*>(&stage)) return "MoveRelative";
    if (dynamic_cast<const mtc::stages::MoveTo*>(&stage)) return "MoveTo";
    if (dynamic_cast<const ReadMeasurement*>(&stage)) return "ReadMeasurement";
    if (dynamic_cast<const mtc::stages::ModifyPlanningScene*>(&stage)) return "ModifyPlanningScene";
    throw std::runtime_error("Unknown transfer stage type: " + stage.name());
  }

  void append(Json& stages, const mtc::Stage& stage, const mtc::Stage& branch, const std::string* parent,
              const mtc::Introspection* introspection, const StageSolutions& solutions) const {
    const auto& label = labels_.at(&stage);
    Json item{{"id", label.id}, {"name", stage.name()}, {"type", type(stage, !parent)},
              {"parent", parent ? Json(*parent) : Json(nullptr)}};
    if (!label.solver.empty()) item["solver"] = label.solver;
    if (!label.phase.empty()) item["phase"] = label.phase;
    if (const auto* read = dynamic_cast<const ReadMeasurement*>(&stage)) {
      item["operation"] = "read_weight";
      item["timeout_s"] = read->timeout_s;
      item["execution"] = "external";
    }
    if (introspection) {
      item["native_id"] = introspection->stageId(&stage);
      const auto found = solutions.find(&stage);
      item["solved"] = found != solutions.end();
      if (found != solutions.end()) {
        const auto& solution = *found->second;
        if (std::isfinite(solution.cost())) item["cost"] = solution.cost();
        if (const auto* path = dynamic_cast<const mtc::SubTrajectory*>(&solution); path && path->trajectory()) {
          item["waypoints"] = path->trajectory()->getWayPointCount();
          item["duration_s"] = path->trajectory()->getDuration();
        }
      }
    }
    stages.push_back(std::move(item));
    if (&stage == branch.parent()) {
      append(stages, branch, branch, &label.id, introspection, solutions);
    } else if (const auto* container = dynamic_cast<const mtc::ContainerBase*>(&stage)) {
      container->traverseChildren([&](const mtc::Stage& child, unsigned int) {
        append(stages, child, branch, &label.id, introspection, solutions);
        return true;
      });
    }
  }

  Json describe(const mtc::Task& task, const mtc::Stage& branch, const mtc::Introspection* introspection,
                const StageSolutions& solutions) const {
    auto stages = Json::array();
    append(stages, *task.stages(), branch, nullptr, introspection, solutions);
    return Json{{"schema", "rebot.mtc.transfer-graph.v1"}, {"stages", std::move(stages)}};
  }

  std::map<const mtc::Stage*, Label> labels_;
};

std::vector<std::string> specimen_contacts(const std::string& side) {
  return {side + "_tcp", side + "_gripper_end", side + "_gripper_left", side + "_gripper_right",
          side + "_gripper_left_asset", side + "_gripper_right_asset"};
}

void add_plan_start(mtc::Task& task, const planning_scene::PlanningScenePtr& scene, TransferGraph* graph) {
  auto stage = std::make_unique<mtc::stages::FixedState>("Measured scene and retained arm targets");
  if (scene) stage->setState(scene);
  if (graph) {
    graph->label(*task.stages(), "task");
    graph->label(*stage, "scene");
  }
  task.add(std::move(stage));
}

std::unique_ptr<mtc::Fallbacks> plan_fallbacks(bool observation, TransferGraph* graph) {
  auto branches = std::make_unique<mtc::Fallbacks>(observation ? "Viewpoints aimed at search region" : "Ranked grasp candidates");
  if (graph) graph->label(*branches, "fallbacks");
  return branches;
}

std::unique_ptr<mtc::stages::MoveTo> pose_stage(const std::string& name,
    const mtc::solvers::PlannerInterfacePtr& solver, const std::string& side, const Json* pose, bool transfer,
    const PlanningClock::time_point* deadline = nullptr) {
  std::unique_ptr<mtc::stages::MoveTo> stage;
  if (transfer) {
    auto move = std::make_unique<CheckedTransferMove>(name, solver);
    move->setDeadline(deadline);
    stage = std::move(move);
  } else {
    stage = std::make_unique<mtc::stages::MoveTo>(name, solver);
  }
  if (pose) {
    stage->setGroup(side + "_arm");
    stage->setIKFrame(side + "_tcp");
    stage->setGoal(rebot_bt::grasp_pose(*pose));
  }
  stage->setTimeout(5.);
  return stage;
}

struct TransferStages {
  TransferGraph graph;
  TransferMotionCache motion_cache;
  std::string source;
  const moveit::core::RobotModel* model = nullptr;
  std::map<std::string, double> open_fingers;
  mtc::solvers::PlannerInterfacePtr finger_planner;
  bool specimen_faces = false;
  bool weigh_transfer = false;
  double start_contact_tolerance = 0.;
  PlanningClock::time_point deadline = PlanningClock::time_point::max();
};

std::map<std::string, double> closed_fingers(const TransferStages& transfer, const Json& value) {
  auto fingers = transfer.open_fingers;
  const auto target = value.get<double>();
  for (auto& [joint, opening] : fingers) {
    require(std::isfinite(target) && transfer.model->getVariableBounds(joint).min_position_ <= target &&
            target < opening, "Invalid closed finger position");
    opening = target;
  }
  return fingers;
}

const std::map<std::string, std::string> transfer_phases{
    {"pregrasp", "PREGRASP"}, {"grasp", "APPROACH"}, {"lift", "LIFT"}, {"carry", "CARRY"},
    {"hover", "DESCEND"}, {"place", "DESCEND"}, {"retreat", "RETREAT"}, {"home", "HOME"},
    {"close", "CLOSE"}, {"open", "RELEASE"}, {"exit", "EXIT"}, {"observation", "OBSERVATION"},
    {"scale_front", "SCALE_FRONT"}, {"base_transit", "BASE_TRANSIT"}, {"home_transit", "HOME_TRANSIT"},
    {"scale_carry", "SCALE_CARRY"}, {"scale_hover", "SCALE_HOVER"}, {"scale_place", "SCALE_PLACE"},
    {"scale_open", "SCALE_RELEASE"}, {"scale_retreat", "SCALE_RETREAT"}, {"scale_regrasp", "SCALE_REGRASP"},
    {"scale_close", "SCALE_CLOSE"}, {"scale_lift", "SCALE_LIFT"}};

Json default_transfer_spec() {
  auto move = [](const char* id, const char* name, const char* target, const char* solver) {
    return Json{{"id", id}, {"name", name}, {"target", target}, {"solver", solver}};
  };
  auto action = [](const char* id, const char* name) {
    return Json{{"id", id}, {"name", name}, {"action", id}};
  };
  auto stages = Json::array({
      move("pregrasp", "Move to pregrasp", "pregrasp", "ompl"),
      move("approach", "Cartesian approach", "grasp", "cartesian"),
      move("close", "Close fingers on specimen", "close", "joint"),
      action("attach", "Preview specimen attachment"),
      move("lift", "Preview lift with specimen", "lift", "cartesian"),
      action("restore_source_collision", "Restore source support collision check"),
      move("carry", "Carry specimen to destination", "carry", "ompl"),
      move("descend", "Descend with specimen", "place", "cartesian"),
      move("open", "Open fingers at destination", "open", "joint"),
      action("detach", "Release specimen into destination scene"),
      move("retreat", "Retreat from placed specimen", "retreat", "cartesian")});
  return Json{{"strategy", "fallbacks"},
              {"branches", Json::array({{{"id", "candidate"}, {"name", "Candidate"}, {"stages", std::move(stages)}}})}};
}

bool valid_stage_name(const std::string& name) {
  // nlohmann::json has already validated the UTF-8 encoding of the string.
  size_t count = 0;
  bool visible = false;
  for (auto it = name.begin(); it != name.end();) {
    uint32_t c = static_cast<unsigned char>(*it++);
    if (c >= 0x80) {
      c &= c < 0xe0 ? 0x1f : c < 0xf0 ? 0x0f : 0x07;
      while (it != name.end() && (static_cast<unsigned char>(*it) & 0xc0) == 0x80)
        c = (c << 6) | (static_cast<unsigned char>(*it++) & 0x3f);
    }
    if (++count > 160 || c < 0x20 || (c >= 0x7f && c <= 0x9f)) return false;
    const bool space = c == 0x20 || c == 0xa0 || c == 0x1680 || (c >= 0x2000 && c <= 0x200a) ||
                       c == 0x2028 || c == 0x2029 || c == 0x202f || c == 0x205f || c == 0x3000;
    visible |= !space;
  }
  return visible;
}

void validate_transfer_spec(const Json& spec) {
  auto valid = [](bool condition, const std::string& field) {
    require(condition, "Invalid MTC transfer " + field);
  };
  auto alphanumeric = [](unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
  };
  std::set<std::string> ids{"task", "scene", "fallbacks"};
  auto validate_stage = [&](const Json& item) {
    valid(item.is_object() && item.contains("id") && item["id"].is_string() &&
          item.contains("name") && item["name"].is_string(), "stage identity");
    const auto& id = item["id"].get_ref<const std::string&>();
    valid(!id.empty() && id.size() <= 64 && alphanumeric(id.front()) &&
          std::all_of(id.begin(), id.end(), [&](unsigned char c) { return alphanumeric(c) || c == '-' || c == '_'; }) &&
          ids.insert(id).second, "ID: " + id);
    valid(valid_stage_name(item["name"].get_ref<const std::string&>()), "name: " + id);
  };
  valid(spec.is_object() && spec.size() == (spec.contains("grasp_profile") ? 3u : 2u) &&
        spec.contains("strategy") && spec.contains("branches") &&
        (spec["strategy"] == "fallbacks" || spec["strategy"] == "alternatives"), "strategy");
  const bool specimen_faces = spec.value("grasp_profile", "") == "specimen_faces";
  const bool held_home = spec.value("grasp_profile", "") == "held_home";
  const bool weigh_transfer = spec.value("grasp_profile", "") == "weigh_transfer";
  valid(!spec.contains("grasp_profile") || specimen_faces || held_home || weigh_transfer, "grasp profile");
  const auto& branches = spec["branches"];
  valid(branches.is_array() && !branches.empty() && branches.size() <= 4, "branch count");
  for (const auto& branch : branches) {
    validate_stage(branch);
    valid(branch.size() == 3 && branch.contains("stages"), "branch fields");
    const auto& stages = branch["stages"];
    valid(stages.is_array() && !stages.empty() && stages.size() <= (weigh_transfer ? 24u : 14u), "stage count");
    for (const auto& stage : stages) {
      validate_stage(stage);
      if (stage.contains("operation")) {
        valid(weigh_transfer && stage.size() == 4 && stage["operation"] == "read_weight" &&
              stage.contains("timeout_s") && stage["timeout_s"].is_number() &&
              std::isfinite(stage["timeout_s"].get<double>()) && stage["timeout_s"] > 0 &&
              stage["timeout_s"] <= 120, "measurement operation or timeout");
      } else if (stage.contains("action")) {
        const auto& action = stage["action"];
        valid(stage.size() == 3 && (weigh_transfer ?
              (action == "scale_detach" || action == "scale_allow_contact" || action == "scale_attach" ||
               action == "restore_scale_collision" || action == "detach") :
              (action == "attach" || action == "restore_source_collision" || action == "detach")), "scene action");
      } else {
        const bool waypoint = weigh_transfer && (stage.value("target", "") == "scale_front" || stage.value("target", "") == "base_transit");
        const bool retreat_offset = stage.value("target", "") == "retreat" && stage.contains("offset_m");
        valid(stage.size() == (waypoint || retreat_offset ? 5u : 4u) && stage.contains("target") && stage["target"].is_string() &&
              stage.contains("solver"), "motion fields");
        const auto& target = stage["target"].get_ref<const std::string&>();
        const auto& solver = stage["solver"];
        valid(transfer_phases.count(target), "motion target");
        if (waypoint || retreat_offset) {
          valid(stage.contains("offset_m") && stage["offset_m"].is_array() && stage["offset_m"].size()==3 &&
                std::all_of(stage["offset_m"].begin(),stage["offset_m"].end(),[](const Json& x){
                  return x.is_number() && std::isfinite(x.get<double>()) && std::abs(x.get<double>())<=1.;}), "waypoint offset");
        }
        if (weigh_transfer) {
          const std::map<std::string, std::string> solvers{
            {"scale_front", "seeded_ompl"}, {"base_transit", "seeded_ompl"}, {"home_transit", "ompl"},
            {"scale_carry", "seeded_ompl"}, {"scale_hover", "cartesian"}, {"scale_place", "cartesian"},
            {"scale_open", "joint"}, {"scale_retreat", "cartesian"}, {"scale_regrasp", "cartesian"},
            {"scale_close", "joint"}, {"scale_lift", "cartesian"}, {"carry", "seeded_ompl"},
            {"hover", "cartesian"}, {"place", "cartesian"}, {"open", "joint"}, {"retreat", "cartesian"}, {"home", "ompl"}};
          // Reuse the existing base waypoint for a straight, attitude-preserving
          // withdrawal before the named HOME turn. Retain old OMPL documents.
          const bool straight_withdrawal = target == "base_transit" && solver == "cartesian";
          valid(solvers.count(target) && (solver == solvers.at(target) || straight_withdrawal),
                "weigh-transfer target or solver");
        } else if (target.rfind("scale_", 0) == 0) {
          valid(false, "motion target");
        } else if (target == "close" || target == "open") {
          valid(solver == "joint", "motion solver");
        } else if (target == "exit") {
          valid(held_home && solver == "cartesian", "motion solver");
        } else if (target == "hover") {
          valid(specimen_faces && solver == "cartesian", "motion solver");
        } else if (target == "observation") {
          valid(held_home && solver == "ompl", "motion solver");
        } else if (target == "home") {
          valid((specimen_faces || held_home) && solver == "ompl", "motion solver");
        } else {
          valid(solver == "ompl" || solver == "cartesian" ||
                (specimen_faces && solver == "seeded_ompl" && (target == "pregrasp" || target == "carry")),
                "motion solver");
        }
      }
    }
  }
}

const mtc::Stage* add_grasp_candidate(mtc::ContainerBase& branches, const Json& choice, const std::string& side,
    const mtc::solvers::PlannerInterfacePtr& pipeline, const mtc::solvers::PlannerInterfacePtr& cart) {
  auto branch = std::make_unique<mtc::SerialContainer>("Candidate " + choice.at("index").dump());
  branch->add(pose_stage("Move to pregrasp", pipeline, side, &choice.at("pregrasp"), false));
  auto approach = pose_stage("Cartesian approach", cart, side, &choice.at("grasp"), false);
  const auto* end_stage = approach.get();
  branch->add(std::move(approach));
  auto attach = std::make_unique<mtc::stages::ModifyPlanningScene>("Preview specimen attachment");
  attach->attachObject(specimen, side + "_tcp");
  branch->add(std::move(attach));
  auto lift = choice.at("grasp");
  lift["position"][2] = lift["position"][2].get<double>() + .05;
  branch->add(pose_stage("Preview lift with specimen", cart, side, &lift, false));
  branches.add(std::move(branch));
  return end_stage;
}

std::map<std::string, double> transfer_seed(const Json& choice, const std::string& side,
                                            const std::string& target) {
  const auto key = target + "_seed";
  require(choice.contains(key), "Missing " + key);
  const auto& values = choice.at(key);
  require(values.is_array() && values.size() == 6, "Invalid " + key);
  std::map<std::string, double> seed;
  for (size_t i = 0; i < values.size(); ++i) {
    const auto& value = values[i];
    require(value.is_number() && std::isfinite(value.get<double>()), "Invalid " + key);
    seed.emplace(side + "_joint" + std::to_string(i + 1), value.get<double>());
  }
  return seed;
}

// Requests locate the first collision shape, not MoveIt's normalized object
// frame. Preserve every shape's relative transform on release and reattachment.
void set_specimen_world_pose(const planning_scene::PlanningScenePtr& scene,
                             const geometry_msgs::msg::PoseStamped& target) {
  moveit_msgs::msg::CollisionObject object;
  require(scene->getCollisionObjectMsg(object, specimen), "Missing world specimen geometry");
  const auto& local = !object.primitive_poses.empty() ? object.primitive_poses.front() :
                      !object.mesh_poses.empty() ? object.mesh_poses.front() : object.plane_poses.at(0);
  const auto transform = [](const geometry_msgs::msg::Pose& pose) {
    Eigen::Isometry3d result = Eigen::Isometry3d::Identity();
    const auto& q = pose.orientation;
    result.linear() = Eigen::Quaterniond(q.w, q.x, q.y, q.z).normalized().toRotationMatrix();
    result.translation() = Eigen::Vector3d(pose.position.x, pose.position.y, pose.position.z);
    return result;
  };
  const Eigen::Isometry3d base = transform(target.pose) * transform(local).inverse();
  object.header = target.header;
  object.pose.position.x = base.translation().x();
  object.pose.position.y = base.translation().y();
  object.pose.position.z = base.translation().z();
  const Eigen::Quaterniond rotation(base.linear());
  object.pose.orientation.x = rotation.x(); object.pose.orientation.y = rotation.y();
  object.pose.orientation.z = rotation.z(); object.pose.orientation.w = rotation.w();
  object.operation = moveit_msgs::msg::CollisionObject::ADD;
  require(scene->processCollisionObjectMsg(object), "Unable to position specimen");
}

// A null choice builds the same native graph without a model, goals, or planners.
const mtc::Stage* add_transfer_branch(mtc::ContainerBase& branches, const Json& definition,
    const Json* choice, const std::string& side, const mtc::solvers::PlannerInterfacePtr& pipeline,
    const mtc::solvers::PlannerInterfacePtr& cart, TransferStages& transfer, bool authored) {
  const auto& name = definition.at("name").get_ref<const std::string&>();
  auto branch = std::make_unique<mtc::SerialContainer>(choice && !authored ? name + " " + choice->at("index").dump() : name);
  transfer.graph.label(*branch, definition.at("id").get_ref<const std::string&>());
  for (const auto& spec : definition.at("stages")) {
    const auto& id = spec.at("id").get_ref<const std::string&>();
    const auto& name = spec.at("name").get_ref<const std::string&>();
    if (spec.contains("operation")) {
      auto stage = std::make_unique<ReadMeasurement>(name, spec.at("timeout_s").get<double>());
      transfer.graph.label(*stage, id, "", "WEIGH");
      branch->add(std::move(stage));
      continue;
    }
    if (spec.contains("action")) {
      auto stage = std::make_unique<mtc::stages::ModifyPlanningScene>(name);
      if (choice) {
        const auto& action = spec.at("action");
        const auto tcp = side + "_tcp";
        if (action == "attach" || action == "scale_attach") {
          if (action == "scale_attach" && choice->contains("scale_regrasp_pose")) {
            const auto regrasp = rebot_bt::grasp_pose(choice->at("scale_regrasp_pose"));
            stage->restrictDirection(mtc::PropagatingEitherWay::FORWARD);
            stage->setCallback([regrasp, tcp](const planning_scene::PlanningScenePtr& scene, const mtc::PropertyMap&) {
              // Reclosing uses the original observed pickup transform. Do not
              // turn an assumed drop onto the scale into a later UTM Z offset.
              set_specimen_world_pose(scene, regrasp);
              moveit_msgs::msg::AttachedCollisionObject attach;
              attach.link_name = tcp;
              attach.object.id = specimen;
              attach.object.operation = moveit_msgs::msg::CollisionObject::ADD;
              require(scene->processAttachedCollisionObjectMsg(attach), "Unable to reattach specimen");
            });
          } else {
            stage->attachObject(specimen, tcp);
          }
          if (action == "scale_attach") stage->allowCollisions(specimen, transfer.source, true);
        } else if (action == "restore_source_collision" || action == "restore_scale_collision") {
          stage->allowCollisions(specimen, transfer.source, false);
        } else if (action == "scale_allow_contact") {
          stage->allowCollisions(specimen, specimen_contacts(side), true);
          stage->allowCollisions(specimen, transfer.source, true);
        } else if (transfer.weigh_transfer) {
          const auto settled = rebot_bt::grasp_pose(choice->at(
              action == "scale_detach" ? "scale_settled_pose" : "object_settled_pose"));
          stage->restrictDirection(mtc::PropagatingEitherWay::FORWARD);
          stage->setCallback([settled, tcp, side](const planning_scene::PlanningScenePtr& scene, const mtc::PropertyMap&) {
            const auto* held = scene->getCurrentState().getAttachedBody(specimen);
            require(held && held->getAttachedLinkName() == tcp, "Missing specimen before settled detach");
            moveit_msgs::msg::AttachedCollisionObject detach;
            detach.link_name = tcp;
            detach.object.id = specimen;
            detach.object.operation = moveit_msgs::msg::CollisionObject::REMOVE;
            require(scene->processAttachedCollisionObjectMsg(detach), "Unable to detach settled specimen");
            set_specimen_world_pose(scene, settled);
            for (const auto& link : specimen_contacts(side))
              scene->getAllowedCollisionMatrixNonConst().setEntry(specimen, link, false);
          });
        } else {
          stage->detachObject(specimen, tcp);
          stage->allowCollisions(specimen, specimen_contacts(side), false);
        }
      }
      transfer.graph.label(*stage, id);
      branch->add(std::move(stage));
      continue;
    }

    const auto& target = spec.at("target").get_ref<const std::string&>();
    const auto& solver = spec.at("solver");
    const Json* original_choice=choice;
    Json offset_choice;
    if (choice && spec.contains("offset_m")) {
      offset_choice=*choice;
      for(size_t axis=0;axis<3;++axis)
        offset_choice[target]["position"][axis]=choice->at(target).at("position").at(axis).get<double>()+spec.at("offset_m").at(axis).get<double>();
      choice=&offset_choice;
    }
    std::unique_ptr<mtc::stages::MoveTo> stage;
    const char* solver_name;
    if (solver == "joint") {
      solver_name = "JointInterpolationPlanner";
      auto move = std::make_unique<CheckedTransferMove>(name, transfer.finger_planner);
      if (authored) move->setDeadline(&transfer.deadline);
      stage = std::move(move);
      if (choice) {
        stage->setGroup(side + "_gripper");
        stage->setGoal(target == "close" || target == "scale_close" ? closed_fingers(transfer, choice->at("closed_finger"))
                                         : transfer.open_fingers);
      }
    } else if (target == "home" || target == "home_transit" || solver == "seeded_ompl") {
      const bool seeded = solver == "seeded_ompl";
      solver_name = seeded ? "PipelinePlanner (ompl/RRTConnect, seeded IK)" : "PipelinePlanner (ompl/RRTConnect)";
      auto move = std::make_unique<CheckedTransferMove>(name, pipeline);
      move->preferIncoming(transfer.weigh_transfer);
      if (authored) move->setDeadline(&transfer.deadline);
      if (choice) {
        move->setGroup(side + "_arm");
        if (seeded) {
          const bool use_incoming = transfer.weigh_transfer && (target == "scale_carry" || target == "scale_front" || target == "base_transit" || side == "left");
          const auto seed = use_incoming && !choice->contains(target + "_seed") ?
              std::map<std::string, double>{} : transfer_seed(*choice, side, target);
          move->setSeededGoal(rebot_bt::grasp_pose(choice->at(target)), side + "_tcp",
                              seed, true);
          if (target == "pregrasp" || transfer.weigh_transfer && (target == "scale_carry" || target == "scale_front"))
            move->setStartContactTolerance(transfer.start_contact_tolerance);
        } else {
          move->setGoal("home");
        }
      }
      move->setTimeout(3.);
      stage = std::move(move);
    } else {
      const auto& planner = solver == "ompl" ? pipeline : cart;
      solver_name = solver == "ompl" ? "PipelinePlanner (ompl/RRTConnect)" : "CartesianPath";
      const Json* pose = nullptr;
      Json lift;
      if (choice) {
        if (target == "lift" && !choice->contains(target)) {
          lift = choice->at("grasp");
          lift["position"][2] = lift["position"][2].get<double>() + .05;
          pose = &lift;
        } else {
          pose = &choice->at(target);
        }
      }
      stage = pose_stage(name, planner, side, pose, true, authored ? &transfer.deadline : nullptr);
    }
    if (transfer.weigh_transfer && choice) {
      // The same withdrawal/HOME prefix also occurs across UTM candidates.
      // Reuse only an exact incoming scene and the complete stage/goal/seed;
      // keep all candidates and solve differing attachments or goals normally.
      const auto key = Json{{"stage", spec},
          {"goal", choice->contains(target) ? choice->at(target) :
              target == "home" || target == "home_transit" ? Json("home") : Json(transfer.open_fingers)},
          {"seed", choice->value(target + "_seed", Json())},
          {"closed_finger", choice->at("closed_finger")}}.dump();
      if (auto* checked = dynamic_cast<CheckedTransferMove*>(stage.get()))
        checked->setCache(&transfer.motion_cache, key, target);
    }
    const auto phase = transfer.specimen_faces && target == "place" ? "TOUCHDOWN" : transfer_phases.at(target);
    transfer.graph.label(*stage, id, solver_name, phase, target);
    branch->add(std::move(stage));
    choice=original_choice;
  }
  const auto* identity = branch.get();
  branches.add(std::move(branch));
  return identity;
}

const mtc::Stage* add_printer_branch(mtc::ContainerBase& branches, const Json& choice, const std::string& side,
    const mtc::solvers::PlannerInterfacePtr& pipeline, const mtc::solvers::PlannerInterfacePtr& cart,
    TransferStages& transfer, const Eigen::Vector3d& outward, double exit_plane, const Json* authored = nullptr,
    const Json* observation_joints = nullptr) {
  auto definition = default_transfer_spec()["branches"].front();
  definition["stages"] = Json::array();
  for (const std::string target : {"pregrasp", "grasp", "close", "attach", "lift", "restore_source_collision", "exit", "home"}) {
    Json step{{"id", target}, {"name", target}};
    if (target == "attach" || target == "restore_source_collision") step["action"] = target;
    else { step["target"] = target; step["solver"] = target == "close" ? "joint" :
        target == "pregrasp" || target == "home" ? "ompl" : "cartesian"; }
    definition["stages"].push_back(step);
  }
  if (authored) definition = *authored;
  auto branch = std::make_unique<mtc::SerialContainer>(definition.at("name").get<std::string>());
  transfer.graph.label(*branch, definition.at("id").get<std::string>());
  for (const auto& entry : definition.at("stages")) {
    const auto id = entry.at("id").get<std::string>(), name = entry.at("name").get<std::string>();
    const auto target = entry.value("target", ""), action = entry.value("action", "");
    std::unique_ptr<mtc::Stage> stage;
    std::string solver;
    if (!action.empty()) {
      auto change = std::make_unique<mtc::stages::ModifyPlanningScene>(name);
      if (action == "attach") change->attachObject(specimen, side + "_tcp");
      else if (action == "restore_source_collision") change->allowCollisions(specimen, transfer.source, false);
      else throw std::runtime_error("Unsupported held-home scene action");
      stage = std::move(change);
    } else if (target == "pregrasp" || target == "grasp") {
      const bool joint = entry.at("solver") == "ompl";
      stage = pose_stage(name, joint ? pipeline : cart, side, &choice.at(target), true, &transfer.deadline);
      solver = joint ? "PipelinePlanner (ompl/RRTConnect)" : "CartesianPath";
    } else if (target == "close" || target == "home" || target == "observation") {
      auto move = std::make_unique<CheckedTransferMove>(name, target == "close" ? transfer.finger_planner : pipeline);
      move->setDeadline(&transfer.deadline);
      move->setGroup(side + (target == "close" ? "_gripper" : "_arm"));
      if (target == "close") move->setGoal(closed_fingers(transfer, choice.at("closed_finger")));
      else if (target == "observation") {
        require(observation_joints && observation_joints->is_object(), "Missing printer observation joint pose");
        const auto joints = observation_joints->get<std::map<std::string, double>>();
        const auto* arm = transfer.model->getJointModelGroup(side + "_arm");
        require(joints.size() == arm->getVariableCount() &&
                std::all_of(arm->getVariableNames().begin(), arm->getVariableNames().end(),
                  [&](const auto& name) { return joints.count(name) && std::isfinite(joints.at(name)); }),
                "Invalid printer observation joint pose");
        move->setGoal(joints);
        move->setTimeout(3.);
      } else {move->setGoal("home"); move->setTimeout(3.);}
      solver = target == "close" ? "JointInterpolationPlanner" : "PipelinePlanner (ompl/RRTConnect)";
      stage = std::move(move);
    } else if (target == "lift" || target == "exit") {
      stage = std::make_unique<PrinterRelative>(name, cart, side,
          target == "lift" ? Eigen::Vector3d(Eigen::Vector3d::UnitZ()) : outward, transfer.deadline,
          target == "exit" ? std::optional<double>(exit_plane) : std::nullopt);
      solver = "CartesianPath";
    } else throw std::runtime_error("Unsupported held-home target");
    transfer.graph.label(*stage, id, solver, target.empty() ? "" : transfer_phases.at(target), target);
    branch->add(std::move(stage));
  }
  const auto* identity = branch.get();
  branches.add(std::move(branch));
  return identity;
}

Json describe_transfer() {
  mtc::Task task("", false);
  task.setName("Specimen transfer");
  TransferStages transfer;
  add_plan_start(task, {}, &transfer.graph);
  auto branches = plan_fallbacks(false, &transfer.graph);
  auto editable = default_transfer_spec();
  const auto* branch = add_transfer_branch(*branches, editable["branches"].front(), nullptr, "", {}, {}, transfer, false);
  task.add(std::move(branches));
  auto description = transfer.graph.describe(task, *branch);
  description["editable"] = std::move(editable);
  return description;
}

std::string support_id(const Json& support, const planning_scene::PlanningScene& scene, bool table_valid) {
  const auto id = support.at("id").get<std::string>();
  const auto& z = support.at("z");
  require(z.is_number() && std::isfinite(z.get<double>()), "Invalid transfer support height");
  if (id == "table_top") {
    require(table_valid, "Missing rigid table collision box");
  } else {
    require(id == "cas_scale_pan" || id == "qm100t_fixed" ||
            id == "ax4lab_printer_left_bed_z" || id == "ax4lab_printer_right_bed_z",
            "Unknown transfer support collision object");
    require(scene.getWorld()->hasObject(id), "Missing transfer support collision object: " + id);
  }
  return id;
}

template <typename T> T read_cdr(const fs::path& path) {
  std::ifstream in(path, std::ios::binary | std::ios::ate);
  const auto size = in.tellg();
  require(size > 0 && size <= 128 * 1024 * 1024, "Invalid scene snapshot size");
  rclcpp::SerializedMessage bytes(static_cast<size_t>(size));
  auto& raw = bytes.get_rcl_serialized_message();
  in.seekg(0);
  require(static_cast<bool>(in.read(reinterpret_cast<char*>(raw.buffer), size)), "Incomplete scene snapshot");
  raw.buffer_length = size;
  T result;
  rclcpp::Serialization<T>().deserialize_message(&bytes, &result);
  return result;
}

template <typename Message> void write_cdr(const fs::path& path, const Message& message) {
  rclcpp::SerializedMessage bytes;
  rclcpp::Serialization<Message>().serialize_message(&message, &bytes);
  const auto& raw = bytes.get_rcl_serialized_message();
  std::ofstream out(path, std::ios::binary);
  out.exceptions(std::ios::badbit | std::ios::failbit);
  out.write(reinterpret_cast<const char*>(raw.buffer), raw.buffer_length);
}

void write_trajectory(const fs::path& path, const moveit_msgs::msg::RobotTrajectory& trajectory) {
  write_cdr(path, trajectory);
}

void validate_segment(const planning_scene::PlanningScenePtr& scene,
                      const trajectory_msgs::msg::JointTrajectory& path,
                      const std::string& group, double start_tolerance) {
  require(!path.points.empty() && path.points.front().positions.size() == path.joint_names.size(),
          "Invalid preplanned segment start");
  const auto& model = scene->getRobotModel();
  const auto* arm = model->getJointModelGroup(group);
  const auto& names = arm->getVariableNames();
  const auto& state = scene->getCurrentState();
  size_t steps = 1;
  for (size_t i = 0; i < path.joint_names.size(); ++i) {
    const auto& joint = path.joint_names[i];
    require(std::find(names.begin(), names.end(), joint) != names.end(), "Unexpected joint in preplanned segment start");
    const double delta = std::abs(path.points.front().positions[i] - state.getVariablePosition(joint));
    require(delta <= start_tolerance,
            "Arm differs from preplanned segment start");
    const auto resolution = model->getJointOfVariable(joint)->getType() == moveit::core::JointModel::PRISMATIC ? .002 : .01;
    steps = std::max(steps, static_cast<size_t>(std::ceil(delta / resolution)));
  }
  const std::atomic_bool stop{false};
  rebot_bt::validate_arm_path(scene, path, group, stop);
  auto planned = state, sample = state;
  planned.setVariablePositions(path.joint_names, path.points.front().positions);
  require(state.satisfiesBounds(arm), "Measured arm is outside joint bounds");
  for (size_t i = 0; i < steps; ++i) {
    state.interpolate(planned, static_cast<double>(i) / steps, sample);
    sample.update();
    require(!scene->isStateColliding(sample, group), "Collision joining preplanned " + group + " trajectory");
  }
  auto& end = scene->getCurrentStateNonConst();
  end.setVariablePositions(path.joint_names, path.points.back().positions);
  end.update();
}

void plan(const rclcpp::Node::SharedPtr& node, const PickPlanningContext& context, const fs::path& dir) {
  const Json request = Json::parse(std::ifstream(dir / "request.json"));
  const auto side = request.at("side").get<std::string>();
  const auto phase = request.at("phase").get<std::string>();
  require(side == "right" || side == "left", "Invalid arm");
  const bool observation = phase == "observe";
  const bool home = phase == "home";
  const bool transfer = phase == "transfer";
  const bool weigh_transfer = phase == "weigh_transfer";
  const bool transfer_route = transfer || weigh_transfer;
  const bool printer_pick = phase == "printer_pick_home";
  const bool validate_transfer = phase == "validate_transfer";
  const bool validate_retreat = phase == "validate_retreat";
  const bool validate_lift = phase == "validate_lift";
  const bool round_trip = observation && request.value("return_home", false);
  require(home || observation || phase == "approach" || phase == "lift" || validate_lift ||
          transfer_route || printer_pick || validate_transfer || validate_retreat, "Invalid pick phase");
  require(!transfer || request.value("preview", false), "Transfer planning requires a private preview scene");
  require(!printer_pick || request.value("preview", false), "Printer pick planning requires a private preview scene");
  const bool authored = request.contains("mtc");
  require(!authored || transfer_route || printer_pick, "Invalid MTC transfer phase");
  if (authored) validate_transfer_spec(request["mtc"]);
  require(weigh_transfer == (authored && request["mtc"].value("grasp_profile", "") == "weigh_transfer"),
          "Weigh transfer requires its held-specimen phase and profile");
  require(!printer_pick || !authored || request["mtc"].value("grasp_profile", "") == "held_home", "Expected held-home profile");
  const auto group = side + "_arm", tcp = side + "_tcp";
  const auto& model = context.model;
  require(model && model->hasLinkModel(tcp), "Unknown TCP");
  require(model->getJointModelGroup(group), "Unknown arm group");
  auto scene = context.scenes.create(read_cdr<moveit_msgs::msg::PlanningScene>(dir / "scene.cdr"));
  rebot_bt::normalize_measured_gripper_start(scene->getCurrentStateNonConst());
  // Workcell meshes touch the rigid table supports where the furniture meets.
  // Scope these contacts to this snapshot and verify that the URDF support
  // cannot move. Moving links and attached payloads retain their collision checks.
  auto allow_support = [&](const char* fixture, const char* support) {
    if (!scene->getWorld()->hasObject(fixture) || !model->hasLinkModel(support)) return;
    for (const auto* link = model->getLinkModel(support); link; link = link->getParentLinkModel()) {
      const auto* joint = link->getParentJointModel();
      if (joint && joint->getType() != moveit::core::JointModel::FIXED) return;
    }
    scene->getAllowedCollisionMatrixNonConst().setEntry(fixture, support, true);
  };
  allow_support("ax4lab_desk_fixed", "table_top");
  allow_support("ax4lab_desk_fixed", "table_underframe");
  allow_support("ax4lab_foamboard_fixed", "table_top");
  const auto& state = scene->getCurrentState();
  // A specimen resting on the wood has zero clearance. Admit round-off at
  // the top face only. FCL still checks every penetrating contact on lift.
  constexpr double epsilon = 1e-8;  // metres
  const auto* table = model->hasLinkModel("table_top") ? model->getLinkModel("table_top") : nullptr;
  const bool table_valid = table && table->getShapes().size() == 1 &&
    table->getShapes()[0]->type == shapes::BOX &&
    model->getRigidlyConnectedParentLinkModel(table) == model->getRootLink();
  const bool explicit_source = transfer_route || printer_pick ||
      ((validate_lift || validate_transfer) && request.contains("source_support"));
  const auto source = explicit_source ? support_id(request.at("source_support"), *scene, table_valid) : std::string{};
  const auto destination = transfer_route ? support_id(request.at("destination_support"), *scene, table_valid) : std::string{};
  const bool transfer_scene = transfer_route || validate_transfer || validate_retreat;
  if (table_valid && (source == "table_top" || (!explicit_source && !transfer_scene))) {
    const auto& box = static_cast<const shapes::Box&>(*table->getShapes()[0]);
    const Eigen::Isometry3d local = state.getCollisionBodyTransform(table, 0).inverse();
    collision_detection::DecideContactFn on_top = [local, top = .5 * box.size[2]](collision_detection::Contact& c) {
      return std::abs(c.depth) <= epsilon && std::abs((local * c.pos).z() - top) <= epsilon &&
             std::abs((local.linear() * c.normal).z()) > .999;
    };
    scene->getAllowedCollisionMatrixNonConst().setEntry(specimen, "table_top", on_top);
  } else if (explicit_source) {
    collision_detection::DecideContactFn on_top =
      [z = request.at("source_support").at("z").get<double>()](collision_detection::Contact& c) {
        return std::abs(c.depth) <= epsilon && std::abs(c.pos.z() - z) <= epsilon &&
               std::abs(c.normal.z()) > .999;
      };
    scene->getAllowedCollisionMatrixNonConst().setEntry(specimen, source, on_top);
  }
  if (weigh_transfer) {
    require(source == "cas_scale_pan" && destination == "qm100t_fixed", "Expected scale and UTM supports");
    collision_detection::DecideContactFn on_top =
      [z = request.at("destination_support").at("z").get<double>()](collision_detection::Contact& c) {
        return std::abs(c.depth) <= epsilon && std::abs(c.pos.z() - z) <= epsilon &&
               std::abs(c.normal.z()) > .999;
      };
    scene->getAllowedCollisionMatrixNonConst().setEntry(specimen, destination, on_top);
  }
  const auto* payload = state.hasAttachedBody(specimen) ? state.getAttachedBody(specimen) : nullptr;
  if (phase == "lift" || validate_lift || validate_transfer || weigh_transfer)
    require(payload && payload->getAttachedLinkName() == tcp, "Missing specimen on selected TCP");
  else if (observation || home) require(!payload, "Scan and empty return require an empty gripper");
  else require(!payload && scene->getWorld()->hasObject(specimen), "Missing observed specimen");
  if (validate_transfer) {
    const auto count = request.value("held_segment_count", Json(3));
    require(count.is_number_integer() && (count == 2 || count == 3 || count == 4), "Invalid held segment count");
    for (size_t i = 2; i < 2 + count.get<size_t>(); ++i) {
      const auto trajectory = read_cdr<moveit_msgs::msg::RobotTrajectory>(dir / ("segment-" + std::to_string(i) + ".cdr"));
      validate_segment(scene, trajectory.joint_trajectory, group, i == 2 ? .015 : 1e-5);
      if (i == 2 && explicit_source) scene->getAllowedCollisionMatrixNonConst().setEntry(specimen, source, false);
    }
    return;
  }
  if (validate_retreat) {
    for (const auto& link : specimen_contacts(side)) scene->getAllowedCollisionMatrixNonConst().setEntry(specimen, link, false);
    const auto trajectory = read_cdr<moveit_msgs::msg::RobotTrajectory>(dir / "lift.cdr");
    validate_segment(scene, trajectory.joint_trajectory, group, .015);
    if (request.value("include_home", false)) {
      const auto home_path = read_cdr<moveit_msgs::msg::RobotTrajectory>(dir / "home.cdr");
      validate_segment(scene, home_path.joint_trajectory, group, 1e-5);
    }
    return;
  }
  if (validate_lift) {
    const auto trajectory = read_cdr<moveit_msgs::msg::RobotTrajectory>(dir / "lift.cdr");
    const auto& path = trajectory.joint_trajectory;
    require(!path.points.empty() && path.points.front().positions.size() == path.joint_names.size(),
            "Invalid preplanned lift start");
    const auto& names = model->getJointModelGroup(group)->getVariableNames();
    for (size_t i = 0; i < path.joint_names.size(); ++i)
      require(std::find(names.begin(), names.end(), path.joint_names[i]) != names.end() &&
              std::abs(path.points.front().positions[i] - state.getVariablePosition(path.joint_names[i])) <= .015,
              "Arm differs from preplanned lift start");
    std::atomic_bool stop{false};
    rebot_bt::validate_arm_path(scene, path, group, stop);
    return;
  }
  if (weigh_transfer && request.value("rank_only", false)) {
    // Ordering only: a local IK miss is not proof of unreachability. Keep all
    // candidates, but try pairs with solved endpoint IK before repeating an
    // expensive scale prefix for each unreachable UTM heading. The native
    // stages still solve and collision-check the exact regrasp attachment.
    const auto* arm = model->getJointModelGroup(group);
    std::map<std::string, std::optional<std::vector<double>>> goals;
    std::map<std::string, std::vector<double>> previous;
    std::vector<std::pair<int, Json>> ordered;
    size_t feasible_pairs = 0;
    for (auto choice : request.at("candidates")) {
      int missing = 0;
      for (const std::string name : {"scale_carry", "carry"}) {
        const auto key = name + choice.at(name).dump() + choice.value(name + "_seed", Json()).dump();
        auto found = goals.find(key);
        if (found == goals.end()) {
          const auto msg = rebot_bt::grasp_pose(choice.at(name));
          Eigen::Isometry3d pose = Eigen::Isometry3d::Identity();
          const auto& q = msg.pose.orientation;
          pose.linear() = Eigen::Quaterniond(q.w, q.x, q.y, q.z).normalized().toRotationMatrix();
          pose.translation() = Eigen::Vector3d(msg.pose.position.x, msg.pose.position.y, msg.pose.position.z);
          std::vector<std::vector<double>> seeds;
          std::vector<double> incoming;
          state.copyJointGroupPositions(arm, incoming);
          seeds.push_back(incoming);
          if (choice.contains(name + "_seed")) seeds.push_back(choice.at(name + "_seed").get<std::vector<double>>());
          if (previous.count(name)) seeds.push_back(previous.at(name));
          std::optional<std::vector<double>> solution;
          for (const auto& seed : seeds) {
            if (seed.size() != arm->getVariableCount()) continue;
            auto target = state;
            target.setJointGroupPositions(arm, seed);
            if (!target.satisfiesBounds(arm)) continue;
            const auto valid = [&scene](moveit::core::RobotState* value,
                const moveit::core::JointModelGroup* group, const double* joints) {
              value->setJointGroupPositions(group, joints);
              value->update();
              return value->satisfiesBounds(group) && !scene->isStateColliding(*value, group->getName());
            };
            if (!target.setFromIK(arm, pose, tcp, .18, valid)) continue;
            std::vector<double> joints;
            target.copyJointGroupPositions(arm, joints);
            previous[name] = joints;
            solution = std::move(joints);
            break;
          }
          found = goals.emplace(key, std::move(solution)).first;
        }
        if (found->second) choice[name + "_seed"] = *found->second;
        else ++missing;
      }
      if (!missing) ++feasible_pairs;
      ordered.emplace_back(missing, std::move(choice));
    }
    std::stable_sort(ordered.begin(), ordered.end(), [](const auto& a, const auto& b) { return a.first < b.first; });
    Json choices = Json::array();
    for (auto& [missing, choice] : ordered) choices.push_back(std::move(choice));
    std::ofstream out(dir / "result.json");
    out << Json{{"candidates", std::move(choices)}, {"unique_goals", goals.size()}, {"feasible_pairs", feasible_pairs}};
    return;
  }
  mtc::Task task;
  task.setRobotModel(model);
  task.setName("Specimen " + side + " " + phase);
  TransferStages transfer_stages;
  transfer_stages.weigh_transfer = weigh_transfer;
  transfer_stages.specimen_faces = authored && request["mtc"].value("grasp_profile", "") == "specimen_faces";
  if (transfer_stages.specimen_faces || weigh_transfer)
    node->get_parameter_or("planning_home_contact_tolerance_m", transfer_stages.start_contact_tolerance, 0.);
  auto* graph = transfer_route || printer_pick ? &transfer_stages.graph : nullptr;
  add_plan_start(task, scene, graph);
  auto cart = std::make_shared<mtc::solvers::CartesianPath>();
  cart->setStepSize(transfer_stages.specimen_faces || weigh_transfer ? .004 : .005);
  cart->setMinFraction(1.);
  const auto cart_velocity = request.value("cartesian_velocity_scale", .1);
  const auto cart_acceleration = request.value("cartesian_acceleration_scale", .1);
  require(cart_velocity > 0. && cart_velocity <= 1. && cart_acceleration > 0. && cart_acceleration <= 1.,
          "Invalid Cartesian planning scaling");
  cart->setMaxVelocityScalingFactor(cart_velocity);
  cart->setMaxAccelerationScalingFactor(cart_acceleration);
  if (transfer_route || printer_pick) {
    transfer_stages.source = source;
    transfer_stages.model = model.get();
    const auto* fingers = model->getJointModelGroup(side + "_gripper");
    require(fingers && fingers->getVariableCount() == 2, "Selected gripper group is unavailable");
    for (const auto& joint : fingers->getVariableNames()) {
      const auto& bounds = model->getVariableBounds(joint);
      const auto value = weigh_transfer ? request.at("open_finger").get<double>() : state.getVariablePosition(joint);
      require(model->getJointOfVariable(joint)->getType() == moveit::core::JointModel::PRISMATIC &&
              bounds.position_bounded_ && std::isfinite(value) &&
              bounds.min_position_ <= value && value <= bounds.max_position_, "Invalid open finger position");
      transfer_stages.open_fingers.emplace(joint, value);
    }
    transfer_stages.finger_planner = rebot_bt::gripper_planner();
    transfer_stages.finger_planner->setMaxVelocityScalingFactor(.1);
    transfer_stages.finger_planner->setMaxAccelerationScalingFactor(.1);
  }
  std::map<const mtc::Stage*, int> end_stages;
  std::map<const mtc::Stage*, int> transfer_branches;
  if (home) {
    require(scene->getWorld()->hasObject(specimen), "No placed specimen for home return");
    auto pipeline = context.pipeline.for_request(node, "");
    pipeline->setMaxVelocityScalingFactor(.1);
    pipeline->setMaxAccelerationScalingFactor(.1);
    auto stage = std::make_unique<mtc::stages::MoveTo>("Return empty arm home", pipeline);
    stage->setGroup(group);
    stage->setGoal("home");
    end_stages[stage.get()] = -1;
    task.add(std::move(stage));
  } else if (phase == "lift") {
    auto stage = pose_stage("Lift held specimen 50 mm", cart, side, &request.at("target"), false);
    end_stages[stage.get()] = -1;
    task.add(std::move(stage));
  } else {
    const auto& choices = request.at("candidates");
    require(choices.is_array() && !choices.empty() && choices.size() <= (observation ? 32u : 60u), "Unexpected number of candidates");
    auto pipeline = context.pipeline.for_request(node, "RRTConnect");
    const auto velocity = request.value("joint_velocity_scale", .1);
    const auto acceleration = request.value("joint_acceleration_scale", .1);
    require(velocity > 0. && velocity <= 1. && acceleration > 0. && acceleration <= 1.,
            "Invalid joint planning scaling");
    pipeline->setMaxVelocityScalingFactor(velocity);
    pipeline->setMaxAccelerationScalingFactor(acceleration);
    if (transfer_stages.specimen_faces || weigh_transfer) {
      // Match the joint-space requests of the verified pick-and-place workflow.
      pipeline->setProperty("num_planning_attempts", 2u);
      pipeline->setProperty("goal_joint_tolerance", .0001);
      moveit_msgs::msg::WorkspaceParameters workspace;
      workspace.header.frame_id = "world";
      workspace.min_corner.x = workspace.min_corner.y = -1.;
      workspace.min_corner.z = -.1;
      workspace.max_corner.x = workspace.max_corner.z = 2.;
      workspace.max_corner.y = 1.;
      pipeline->setProperty("workspace_parameters", workspace);
    }
    if (transfer_route) {
      const auto spec = authored ? request["mtc"] : default_transfer_spec();
      std::unique_ptr<mtc::ContainerBase> branches;
      if (spec["strategy"] == "alternatives") {
        branches = std::make_unique<mtc::Alternatives>("Transfer alternatives");
        graph->label(*branches, "fallbacks");
      } else {
        branches = plan_fallbacks(false, graph);
      }
      // A Fallbacks container first tries all ranked grasps for the first design.
      for (const auto& branch : spec["branches"]) {
        for (const auto& choice : choices) {
          const auto* stage = add_transfer_branch(*branches, branch, &choice, side, pipeline, cart,
                                                  transfer_stages, authored);
          transfer_branches.emplace(stage, choice.at("index").get<int>());
        }
      }
      task.add(std::move(branches));
    } else if (printer_pick) {
      const auto& vector = request.at("printer_exit_direction");
      require(vector.is_array() && vector.size() == 3 &&
              std::all_of(vector.begin(), vector.end(), [](const Json& value) { return value.is_number(); }),
              "Invalid printer exit direction");
      Eigen::Vector3d outward(vector[0].get<double>(), vector[1].get<double>(), vector[2].get<double>());
      require(outward.allFinite() && std::abs(outward.z()) <= 1e-6 && std::abs(outward.norm() - 1.) <= 1e-6,
              "Invalid printer exit direction");
      outward.z() = 0.;
      outward.normalize();
      const auto& plane = request.at("printer_exit_plane_m");
      require(plane.is_number() && std::isfinite(plane.get<double>()), "Invalid printer exit plane");
      auto branches = authored && request["mtc"]["strategy"] == "alternatives" ?
          std::unique_ptr<mtc::ContainerBase>(std::make_unique<mtc::Alternatives>("Ranked grasp candidates")) :
          std::unique_ptr<mtc::ContainerBase>(plan_fallbacks(false, graph));
      if (graph) graph->label(*branches, "fallbacks");
      for (const auto& choice : choices) {
        const auto definitions = authored ? request["mtc"]["branches"] : Json::array({nullptr});
        for (const auto& definition : definitions) {
          const auto* stage = add_printer_branch(*branches, choice, side, pipeline, cart, transfer_stages,
                outward, plane.get<double>(), definition.is_null() ? nullptr : &definition,
                request.contains("observation_joints") ? &request.at("observation_joints") : nullptr);
          transfer_branches.emplace(stage, choice.at("index").get<int>());
        }
      }
      task.add(std::move(branches));
    } else {
      auto branches = plan_fallbacks(observation, nullptr);
      for (const auto& choice : choices) {
        if (!observation) {
          const auto* approach = add_grasp_candidate(*branches, choice, side, pipeline, cart);
          end_stages[approach] = choice.at("index").get<int>();
          continue;
        }
        auto view = pose_stage("Observe scan region #" + choice.at("index").dump(), pipeline, side,
                               &choice.at("target"), false);
        end_stages[view.get()] = choice.at("index").get<int>();
        if (round_trip) {
          auto route = std::make_unique<mtc::SerialContainer>("Capture and home");
          route->add(std::move(view));
          auto home = std::make_unique<mtc::stages::MoveTo>("Return home after exposure", pipeline);
          home->setGroup(group);
          home->setGoal("home");
          route->add(std::move(home));
          branches->add(std::move(route));
        } else {
          branches->add(std::move(view));
        }
      }
      task.add(std::move(branches));
    }
  }
  // Each IK/OMPL attempt still has its own timeout. Do not discard later
  // transfer candidates because earlier branches consumed a global budget.
  task.setTimeout(observation ? 35. : std::numeric_limits<double>::infinity());
  transfer_stages.deadline = observation ? PlanningClock::now() + std::chrono::seconds(35)
                                        : PlanningClock::time_point::max();
  if (!task.plan(1) || task.solutions().empty()) {
    std::ostringstream error;
    task.explainFailure(error);
    throw std::runtime_error("MTC planning failed: " + error.str());
  }
  if (transfer_route || printer_pick) {
    std::vector<const mtc::SubTrajectory*> paths;
    StageSolutions solutions;
    collect_transfer_solution(*task.solutions().front(), group, paths, solutions);
    if (printer_pick && !authored) {
      const auto& end = task.solutions().front()->end()->scene()->getCurrentState();
      const auto* held = end.getAttachedBody(specimen);
      require(paths.size() == 5 && held && held->getAttachedLinkName() == tcp, "Incomplete MTC printer pick solution");
    } else {
      require(authored || paths.size() == 6, "Incomplete MTC transfer solution");
    }
    const auto winner = std::find_if(transfer_branches.begin(), transfer_branches.end(), [&](const auto& item) {
      return solutions.count(item.first);
    });
    require(winner != transfer_branches.end(), "Unknown MTC transfer branch");
    auto arm_stages = Json::array();
    for (size_t i = 0; i < paths.size(); ++i) {
      arm_stages.push_back(graph->target(*paths[i]->creator()));
      moveit_msgs::msg::RobotTrajectory trajectory;
      paths[i]->trajectory()->getRobotTrajectoryMsg(trajectory);
      write_trajectory(dir / ("segment-" + std::to_string(i) + ".cdr"), trajectory);
    }
    // An authored waypoint is an intermediate point of one timed trajectory,
    // not a second action goal with a stop at its boundary.
    auto continuous = Json::array();
    for(size_t i=0;(weigh_transfer || printer_pick) && i+1<paths.size();++i) {
      const auto target=arm_stages[i].get<std::string>();
      const auto following=arm_stages[i+1].get<std::string>();
      size_t last=i;
      if(printer_pick && target=="lift" && following=="exit") {
        last=i+1;
        while(last+1<paths.size() && (arm_stages[last+1]=="observation" || arm_stages[last+1]=="home"))++last;
      } else if(weigh_transfer && target=="base_transit" && following=="home_transit" && i+2<paths.size() &&
         arm_stages[i+2]=="carry")last=i+2;
      else if(weigh_transfer && ((target=="scale_front" && following=="scale_carry") ||
              ((target=="base_transit" || target=="home_transit") && following=="carry")))last=i+1;
      else continue;
      robot_trajectory::RobotTrajectory joined(model,group);
      for(size_t segment=i;segment<=last;++segment) {
        const auto& path=*paths[segment]->trajectory();
        for(size_t point=(segment==i?0:1);point<path.getWayPointCount();++point)
          joined.addSuffixWayPoint(path.getWayPoint(point),0.);
      }
      trajectory_processing::TimeOptimalTrajectoryGeneration timing(.001,.01,1e-6);
      const auto joined_velocity=printer_pick?std::min(cart_velocity,request.value("joint_velocity_scale",.1)):
                                              request.value("joint_velocity_scale",.1);
      const auto joined_acceleration=printer_pick?std::min(cart_acceleration,request.value("joint_acceleration_scale",.1)):
                                                  request.value("joint_acceleration_scale",.1);
      require(timing.computeTimeStamps(joined,joined_velocity,joined_acceleration),"Could not time continuous waypoint route");
      moveit_msgs::msg::RobotTrajectory merged;joined.getRobotTrajectoryMsg(merged);
      const std::atomic_bool stop{false};
      size_t validation_segments=0;
      if(printer_pick) {
        // Retiming rounds only the intermediate waypoint. Keep the original
        // lift/source-contact boundary in validation, without an action stop.
        const auto& lift_end=paths[i]->trajectory()->getLastWayPoint();
        const auto& points=merged.joint_trajectory.points;
        require(points.size()>=3,"Incomplete continuous printer withdrawal");
        size_t boundary=1;
        double nearest=std::numeric_limits<double>::infinity();
        for(size_t point=1;point+1<points.size();++point) {
          double distance=0.;
          for(size_t joint=0;joint<merged.joint_trajectory.joint_names.size();++joint) {
            const auto delta=points[point].positions[joint]-lift_end.getVariablePosition(merged.joint_trajectory.joint_names[joint]);
            distance+=delta*delta;
          }
          if(distance<nearest) {nearest=distance;boundary=point;}
        }
        auto lifted=paths[i]->start()->scene()->diff();
        for(size_t part=0;part<2;++part) {
          auto portion=merged;
          const auto begin=part==0?0:boundary, end=part==0?boundary+1:points.size();
          portion.joint_trajectory.points.assign(points.begin()+begin,points.begin()+end);
          const auto offset=rclcpp::Duration(portion.joint_trajectory.points.front().time_from_start);
          for(auto& point:portion.joint_trajectory.points)
            point.time_from_start=rclcpp::Duration(point.time_from_start)-offset;
          if(part==1)lifted->getAllowedCollisionMatrixNonConst().setEntry(specimen,source,false);
          validate_segment(lifted,portion.joint_trajectory,group,1e-5);
          write_trajectory(dir/("continuous-"+std::to_string(continuous.size())+"-validation-"+std::to_string(part)+".cdr"),portion);
        }
        validation_segments=2;
      } else rebot_bt::validate_arm_path(paths[i]->start()->scene()->diff(),merged.joint_trajectory,group,stop);
      write_trajectory(dir/("continuous-"+std::to_string(continuous.size())+".cdr"),merged);
      auto targets=Json::array();
      for(size_t segment=i;segment<=last;++segment)targets.push_back(arm_stages[segment]);
      continuous.push_back(Json{{"targets",std::move(targets)}, {"duration_s",joined.getDuration()},
                                {"validation_segments",validation_segments}});
      i=last;  // A HOME tail already included above must not become a second group.
    }
    std::ofstream out(dir / "result.json");
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out << Json{{"index", winner->second}, {"segments", paths.size()},
                {"continuous_segments",continuous},
                {"prefix_cache_hits", transfer_stages.motion_cache.hits},
                {"motion_cache_hits_by_target", transfer_stages.motion_cache.hits_by_target},
                {"arm_stages", std::move(arm_stages)},
                {"mtc_graph", graph->solved(task, *winner->first, solutions, side, winner->second)}};
    if (weigh_transfer) {
      moveit_msgs::msg::PlanningScene final_scene;
      task.solutions().front()->end()->scene()->getPlanningSceneMsg(final_scene);
      write_cdr(dir / "final-scene.cdr", final_scene);
    }
    return;
  }
  moveit_task_constructor_msgs::msg::Solution result;
  task.solutions().front()->toMsg(result, &task.introspection());
  std::vector<const moveit_task_constructor_msgs::msg::SubTrajectory*> paths;
  for (const auto& segment : result.sub_trajectory)
    if (!segment.trajectory.joint_trajectory.points.empty()) paths.push_back(&segment);
  require(paths.size() == (phase == "approach" ? 3u : round_trip ? 2u : 1u), "Incomplete MTC pick solution");
  const auto& introspection = task.introspection();
  auto winner = std::find_if(end_stages.begin(), end_stages.end(), [&](const auto& item) {
    return introspection.stageId(item.first) == paths[phase == "approach" ? 1 : 0]->info.stage_id;
  });
  require(winner != end_stages.end(), "Unknown MTC solution branch");
  std::atomic_bool stop{false};
  // A validated preview retains its lift for rechecking after measured contact.
  const size_t count = phase == "approach" && !request.value("preview", false) ? 2 : paths.size();
  for (size_t i = 0; i < count; ++i) {
    const auto& trajectory = paths[i]->trajectory;
    // The last preview segment carries the specimen in the MTC solution.
    const auto path_scene = i == 2 ? task.solutions().front()->end()->scene()->diff() : scene;
    rebot_bt::validate_arm_path(path_scene, trajectory.joint_trajectory, group, stop);
    write_trajectory(dir / ("segment-" + std::to_string(i) + ".cdr"), trajectory);
  }
  std::ofstream out(dir / "result.json");
  out.exceptions(std::ios::badbit | std::ios::failbit);
  out << Json{{"index", winner->second}, {"segments", count}};
}

bool planner_parameter(const std::string& name) {
  // Keep in step with the console's MoveIt parameter importer.
  for (const std::string prefix : {"robot_description", "ompl.", "planning_recovery_"})
    if (name.rfind(prefix, 0) == 0) return true;
  static const std::set<std::string> names = {
    "planning_pipelines", "default_planning_pipeline", "planning_physical_execution",
    "planning_home_contact_tolerance_m", "planning_transit_clearance_m",
    "planning_clearance_transition_rad", "planning_clearance_transition_m"};
  return names.count(name) != 0;
}

void worker_reply(const Json& response) {
  std::cout << "REBOT_PICK_PLAN " << response.dump(-1, ' ', false, Json::error_handler_t::replace) << std::endl;
}

void run_worker(const rclcpp::Node::SharedPtr& node) {
  using namespace std::chrono_literals;
  auto configuration = std::make_shared<rclcpp::AsyncParametersClient>(node, "/move_group");
  auto names = node->list_parameters({}, 0).names;
  names.erase(std::remove_if(names.begin(), names.end(), [](const auto& name) {
    return !planner_parameter(name);
  }), names.end());
  const auto expected = node->get_parameters(names);
  auto changed = std::make_shared<std::atomic_bool>(false);
  auto events = node->create_subscription<rcl_interfaces::msg::ParameterEvent>(
    "/parameter_events", rclcpp::ParameterEventsQoS(),
    [changed](const rcl_interfaces::msg::ParameterEvent::ConstSharedPtr event) {
      if (event->node != "/move_group") return;
      for (const auto* params : {&event->new_parameters, &event->changed_parameters, &event->deleted_parameters})
        for (const auto& parameter : *params)
          if (planner_parameter(parameter.name)) *changed = true;
    });
  const PickPlanningContext context(node, true);
  rebot_bt::LiveSceneSnapshot snapshot(node);
  struct MemoryState { std::mutex mutex; rebot_bt::IdleMemory idle; };
  const auto memory=std::make_shared<MemoryState>();
  const auto memory_timer=node->create_wall_timer(1s,[memory,logger=node->get_logger()] {
    std::unique_lock<std::mutex> lock(memory->mutex,std::try_to_lock);
    if(!lock.owns_lock())return;
    memory->idle.poll(true,rebot_bt::IdleMemory::Clock::now(),[&] {
      const auto result=rebot_bt::reclaim_unused_heap();
      if(result.attempted)RCLCPP_INFO(logger,
        "Idle heap reclaim: free_mib=%.1f elapsed_ms=%.2f; preloaded planner retained",
        result.free_bytes/1048576.,result.milliseconds);
    });
  });
  worker_reply({{"ok", true}});
  for (std::string line; rclcpp::ok() && std::getline(std::cin, line);) {
    std::lock_guard<std::mutex> memory_lock(memory->mutex);
    memory->idle.activity();
    bool configuration_ready = false;
    try {
      if (!configuration->wait_for_service(3s))
        throw std::runtime_error("Active MoveIt configuration service unavailable");
      const auto current = configuration->get_parameters(names);
      require(current.wait_for(3s) == std::future_status::ready, "Active MoveIt configuration read timed out");
      if (*changed || current.get() != expected) {
        worker_reply({{"ok", false}, {"configuration_ready", false}, {"reload", true},
                      {"error", "Active MoveIt planning configuration changed"}});
        return;
      }
      configuration_ready = true;
      const auto request = Json::parse(line);
      rebot_bt::dispatch_pick_worker_request(request,
        [&](const fs::path& dir) {
          if (request.value("scene_snapshot", false)) snapshot.write(dir);
          else plan(node, context, dir);
        });
      worker_reply({{"ok", true}, {"configuration_ready", true}});
    } catch (const std::exception& e) {
      worker_reply({{"ok", false}, {"configuration_ready", configuration_ready}, {"error", e.what()}});
    }
    memory->idle.activity();
  }
  memory_timer->cancel();
  (void)events;
}

int main(int argc, char** argv) {
  if (argc == 2 && std::string_view(argv[1]) == "--describe-transfer") {
    try {
      std::cout << describe_transfer().dump() << '\n';
      return 0;
    } catch (const std::exception& e) {
      std::cerr << e.what() << '\n';
      return 1;
    }
  }
  rclcpp::init(argc, argv);
  auto node = std::make_shared<rclcpp::Node>("graspnet_pick_planner",
      rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(node);
  std::thread spin([&]{ executor.spin(); });
  int code = 0;
  try {
    require(argc >= 2, "Pass the private pick planning directory");
    if (std::string_view(argv[1]) == "--worker")
      run_worker(node);
    else
      plan(node, PickPlanningContext(node, false), fs::path(argv[1]));
  } catch (const std::exception& e) {
    RCLCPP_ERROR(node->get_logger(), "%s", e.what());
    code = 1;
  }
  rclcpp::shutdown();
  spin.join();
  return code;
}
