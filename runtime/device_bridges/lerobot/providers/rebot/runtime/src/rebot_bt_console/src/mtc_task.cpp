#include <filesystem>
#include <fstream>
#include <future>
#include "rebot_bt_console/arm_path.hpp"
#include "rebot_bt_console/grasp_candidate.hpp"
#include "rebot_bt_console/gripper_planner.hpp"
#include "rebot_bt_console/motion.hpp"
#include "rebot_bt_console/preplan_scene.hpp"
#include "rebot_bt_console/tray_release.hpp"
#include "rebot_bt_console/validation.hpp"
#include <geometric_shapes/shapes.h>
#include <geometry_msgs/msg/vector3_stamped.hpp>
#include <moveit/kinematics_base/kinematics_base.hpp>
#include <moveit/task_constructor/introspection.h>
#include <moveit/task_constructor/container.h>
#include <moveit/task_constructor/stages/current_state.h>
#include <moveit/task_constructor/stages/generate_pose.h>
#include <moveit/task_constructor/stages/generate_grasp_pose.h>
#include <moveit/task_constructor/stages/generate_place_pose.h>
#include <moveit/task_constructor/stages/compute_ik.h>
#include <moveit/task_constructor/stages/modify_planning_scene.h>
#include <moveit/task_constructor/solvers/cartesian_path.h>
#include <moveit/task_constructor/solvers/joint_interpolation.h>
#include <moveit/task_constructor/solvers/pipeline_planner.h>
#include <moveit/task_constructor/stages/connect.h>
#include <moveit/task_constructor/stages/fixed_state.h>
#include <moveit/task_constructor/stages/move_relative.h>
#include <moveit/task_constructor/stages/move_to.h>
#include <moveit/task_constructor/task.h>
#include <sstream>

namespace rebot_bt {
namespace mtc = moveit::task_constructor;
namespace {
using JointPositions = std::map<std::string, double>;
using namespace std::chrono_literals;

JointPositions measured_positions(const sensor_msgs::msg::JointState& state,
                                  const moveit::core::RobotModelConstPtr& model) {
  require(state.name.size() == state.position.size(), "Malformed joint state");
  JointPositions positions;
  for (size_t i = 0; i < state.name.size(); ++i)
    require(!state.name[i].empty() && std::isfinite(state.position[i]) && positions.emplace(state.name[i], state.position[i]).second,
            "Invalid or duplicate measured joint: " + state.name[i]);
  if (model) {
    for (const auto* joint : model->getActiveJointModels())
      for (const auto& name : joint->getVariableNames())
        require(positions.count(name), "Measured state is missing joint: " + name);
  }
  return positions;
}

std::string tool_frame(const moveit::core::JointModelGroup& group) {
  const auto& model = group.getParentModel();
  const auto tcp = group.getName().substr(0, group.getName().find('_')) + "_tcp";
  if (model.hasLinkModel(tcp)) return tcp;
  const auto solver = group.getSolverInstance();
  if (solver && model.hasLinkModel(solver->getTipFrame())) return solver->getTipFrame();
  throw std::runtime_error("Tool frame unavailable for " + group.getName());
}

Eigen::Isometry3d object_pose(const planning_scene::PlanningScene& scene, const std::string& id) {
  const auto object = scene.getWorld()->getObject(id);
  require(object && !object->shapes_.empty(), "Missing MTC scene object: " + id);
  const auto& frame = object->pose_;
  require(frame.matrix().allFinite() && frame.linear().isUnitary(1e-6) &&
          std::abs(frame.linear().determinant() - 1.) <= 1e-6, "Invalid MTC scene object transform: " + id);
  return frame;
}

geometry_msgs::msg::PoseStamped tcp_goal(const planning_scene::PlanningScene& scene, const SceneTarget& target) {
  const auto& q = target.quaternion_xyzw;
  auto offset = Eigen::Isometry3d::Identity();
  offset.translation() = Eigen::Map<const Eigen::Vector3d>(target.xyz_m.data());
  offset.linear() = Eigen::Quaterniond(q[3], q[0], q[1], q[2]).normalized().toRotationMatrix();
  const auto goal = object_pose(scene, target.object) * offset;
  require(goal.matrix().allFinite(), "Invalid scene TCP goal: " + target.object);
  geometry_msgs::msg::PoseStamped result;
  result.header.frame_id = scene.getPlanningFrame();
  auto& position = result.pose.position;
  position.x = goal.translation().x();
  position.y = goal.translation().y();
  position.z = goal.translation().z();
  const Eigen::Quaterniond rotation(goal.linear());
  auto& orientation = result.pose.orientation;
  orientation.x = rotation.x();
  orientation.y = rotation.y();
  orientation.z = rotation.z();
  orientation.w = rotation.w();
  return result;
}

void visit_stages(const std::vector<NativeStageSpec>& stages,
                  const std::function<void(const NativeStageSpec&)>& visit) {
  for (const auto& stage : stages) {
    visit(stage);
    visit_stages(stage.children, visit);
  }
}

planning_scene::PlanningScenePtr add_task_keepouts(const planning_scene::PlanningScenePtr& scene,
                                                   const NativeMtcSpec& spec) {
  planning_scene::PlanningScenePtr keepouts;
  size_t count = 0;
  visit_stages(spec.stages, [&](const auto& stage) {
    if (!stage.scene_target) return;
    object_pose(*scene, stage.scene_target->object);
    for (const auto& box : stage.scene_target->keepouts) {
      if (!keepouts) {
        keepouts = scene->diff();
        keepouts->getWorldNonConst()->clearObjects();
      }
      const auto frame = object_pose(*scene, box.object);
      const auto center = frame * Eigen::Translation3d(Eigen::Map<const Eigen::Vector3d>(box.xyz_m.data()));
      require(center.matrix().allFinite(), "Invalid MTC keepout transform: " + box.object);
      const auto id = "__mtc_private_keepout_" + std::to_string(count++);
      require(!scene->getWorld()->hasObject(id), "Existing scene object conflicts with MTC keepout: " + id);
      auto shape = std::make_shared<shapes::Box>(box.size_m[0], box.size_m[1], box.size_m[2]);
      keepouts->getWorldNonConst()->addToObject(id, center, shape, Eigen::Isometry3d::Identity());
    }
  });
  if (keepouts) {
    for (const auto& id : keepouts->getWorld()->getObjectIds()) {
      const auto box = keepouts->getWorld()->getObject(id);
      scene->getWorldNonConst()->addToObject(id, box->pose_, box->shapes_, box->shape_poses_);
      scene->getAllowedCollisionMatrixNonConst().setDefaultEntry(id, false);
    }
    check_keepout_clearance(*keepouts, scene->getCurrentState());
  }
  return keepouts;
}

struct StageBuilder {
  const NativeMtcSpec& spec;
  const planning_scene::PlanningScenePtr scene;
  const mtc::solvers::PlannerInterfacePtr joint, ompl, cartesian, fingers;
  const std::optional<GraspCandidate>& capture;
  const std::function<void(const planning_scene::PlanningScenePtr&)> synchronize_current;
  double velocity, acceleration;
  bool tray_drop;
  std::map<std::string, mtc::Stage*> stages;
  std::map<const mtc::Stage*, const NativeStageSpec*> scene_stages;

  mtc::Stage::pointer make(const NativeStageSpec& stage, const std::string& inherited_group) {
    auto result = build(stage, inherited_group);
    require(stages.emplace(stage.id, result.get()).second, "Duplicate native stage ID: " + stage.id);
    if (stage.kind == NativeStageKind::ModifyPlanningScene) scene_stages.emplace(result.get(), &stage);
    return result;
  }

  geometry_msgs::msg::PoseStamped pose(const NativeStageSpec& stage) const {
    require(scene->knowsFrameTransform(stage.pose_frame), "Unknown MTC pose frame: " + stage.pose_frame);
    geometry_msgs::msg::PoseStamped result;
    result.header.frame_id = stage.pose_frame;
    result.pose.position.x = stage.xyz_m[0];
    result.pose.position.y = stage.xyz_m[1];
    result.pose.position.z = stage.xyz_m[2];
    result.pose.orientation.x = stage.quaternion_xyzw[0];
    result.pose.orientation.y = stage.quaternion_xyzw[1];
    result.pose.orientation.z = stage.quaternion_xyzw[2];
    result.pose.orientation.w = stage.quaternion_xyzw[3];
    return result;
  }

  void monitor(mtc::MonitoringGenerator& generator, const NativeStageSpec& stage) const {
    const auto found = stages.find(stage.monitor);
    require(found != stages.end(), "MTC monitor must refer to an earlier stage: " + stage.monitor);
    generator.setMonitoredStage(found->second);
  }

  void object(const NativeStageSpec& stage) const {
    require(scene->getWorld()->hasObject(stage.object) || scene->getCurrentState().hasAttachedBody(stage.object),
            "Missing MTC scene object: " + stage.object);
    require(stage.object.rfind("__mtc_private_keepout_", 0) != 0, "Private keepouts cannot be modified");
  }

  mtc::Stage::pointer build(const NativeStageSpec& stage, const std::string& inherited_group) {
    const auto group_name = stage.group.empty() ? inherited_group : stage.group;
    const auto* group = scene->getRobotModel()->getJointModelGroup(group_name);
    require(group != nullptr, "Unknown planning group: " + group_name);
    auto solver = group_name.find("gripper") != std::string::npos ? fingers : joint;
    if (stage.solver == NativeSolver::Ompl) solver = ompl;
    else if (stage.solver == NativeSolver::Cartesian) solver = cartesian;
    constexpr double stage_timeout = 5.;
    switch (stage.kind) {
      case NativeStageKind::FixedState: {
        auto fixed_scene = scene->diff();
        auto& state = fixed_scene->getCurrentStateNonConst();
        if (stage.target != "current")
          require(state.setToDefaultValues(group, stage.target), "Unknown SRDF pose for " + group_name + ": " + stage.target);
        state.update();
        return std::make_unique<mtc::stages::FixedState>(stage.name, fixed_scene);
      }
      case NativeStageKind::CurrentState: {
        auto current = std::make_unique<mtc::stages::CurrentState>(stage.name);
        // Native CurrentState obtains the complete world and attachments. Apply
        // our fresh measured/retained model coordinates before consumers run.
        current->addSolutionCallback([sync = synchronize_current](const mtc::SolutionBase& solution) {
          if (!solution.isFailure()) sync(std::const_pointer_cast<planning_scene::PlanningScene>(solution.end()->scene()));
        });
        return current;
      }
      case NativeStageKind::MoveTo: {
        require(static_cast<bool>(solver), "OMPL planning pipeline unavailable");
        auto move = std::make_unique<mtc::stages::MoveTo>(stage.name, solver);
        move->setGroup(group_name);
        if (stage.scene_target) {
          move->setIKFrame(tool_frame(*group));
          move->setGoal(tcp_goal(*scene, *stage.scene_target));
        } else if (stage.visual_target) {
          const auto& candidate = capture.value();
          move->setIKFrame(tool_frame(*group));
          move->setGoal(*stage.visual_target == NativeVisualTarget::Pregrasp ? candidate.pregrasp : candidate.grasp);
        } else {
          JointPositions named;
          require(group->getVariableDefaultPositions(stage.target, named), "Unknown SRDF pose for " + group_name + ": " + stage.target);
          move->setGoal(stage.target);
        }
        move->setTimeout(stage_timeout);
        return move;
      }
      case NativeStageKind::MoveRelative: {
        const auto tip = tool_frame(*group);
        auto move = std::make_unique<mtc::stages::MoveRelative>(stage.name, cartesian);
        move->setGroup(group_name);
        move->setIKFrame(tip);
        geometry_msgs::msg::Vector3Stamped direction;
        direction.header.frame_id = stage.frame == NativeFrame::Tool ? tip : scene->getPlanningFrame();
        const auto sign = std::copysign(1., stage.distance);
        switch (stage.axis) {
          case 'x': direction.vector.x = sign; break;
          case 'y': direction.vector.y = sign; break;
          case 'z': direction.vector.z = sign; break;
        }
        const auto distance = std::abs(stage.distance);
        move->setDirection(direction);
        move->setMinMaxDistance(distance, distance);
        move->setTimeout(stage_timeout);
        return move;
      }
      case NativeStageKind::Connect: {
        require(static_cast<bool>(solver), "OMPL planning pipeline unavailable");
        auto connect = std::make_unique<mtc::stages::Connect>(
            stage.name, mtc::stages::Connect::GroupPlannerVector{{group_name, solver}});
        connect->setTimeout(stage_timeout);
        return connect;
      }
      case NativeStageKind::GeneratePose: {
        auto generator = std::make_unique<mtc::stages::GeneratePose>(stage.name);
        generator->setPose(pose(stage));
        monitor(*generator, stage);
        return generator;
      }
      case NativeStageKind::GenerateGraspPose: {
        object(stage);
        require(scene->getRobotModel()->getEndEffector(stage.eef), "Unknown end effector: " + stage.eef);
        auto generator = std::make_unique<mtc::stages::GenerateGraspPose>(stage.name);
        generator->setObject(stage.object);
        generator->setEndEffector(stage.eef);
        generator->setPreGraspPose(stage.pregrasp);
        generator->setGraspPose(stage.grasp);
        generator->setAngleDelta(stage.angle_delta);
        monitor(*generator, stage);
        return generator;
      }
      case NativeStageKind::GeneratePlacePose: {
        object(stage);
        auto generator = std::make_unique<mtc::stages::GeneratePlacePose>(stage.name);
        generator->setObject(stage.object);
        generator->setPose(pose(stage));
        monitor(*generator, stage);
        return generator;
      }
      case NativeStageKind::ComputeIK: {
        require(scene->getRobotModel()->getEndEffector(stage.eef), "Unknown end effector: " + stage.eef);
        require(scene->getRobotModel()->hasLinkModel(stage.ik_frame), "Unknown IK frame: " + stage.ik_frame);
        auto wrapper = std::make_unique<mtc::stages::ComputeIK>(stage.name, make(stage.children.at(0), group_name));
        wrapper->setGroup(group_name);
        wrapper->setEndEffector(stage.eef);
        wrapper->setIKFrame(stage.ik_frame);
        wrapper->setMaxIKSolutions(stage.max_solutions);
        wrapper->setMinSolutionDistance(stage.min_solution_distance);
        wrapper->setTimeout(stage.timeout);
        wrapper->properties().configureInitFrom(mtc::Stage::INTERFACE, {"target_pose"});
        return wrapper;
      }
      case NativeStageKind::ModifyPlanningScene: {
        object(stage);
        auto modify = std::make_unique<mtc::stages::ModifyPlanningScene>(stage.name);
        if (stage.operation == "attach" || stage.operation == "detach") {
          require(scene->getRobotModel()->hasLinkModel(stage.link), "Unknown attachment link: " + stage.link);
          if (stage.operation == "attach") modify->attachObject(stage.object, stage.link);
          else detach_specimen(*modify, stage, tray_drop);
        } else {
          for (const auto& link : stage.links)
            require(scene->getRobotModel()->hasLinkModel(link), "Unknown collision link: " + link);
          modify->allowCollisions(stage.object, stage.links, stage.operation == "allow_collision");
        }
        return modify;
      }
      case NativeStageKind::SerialContainer:
      case NativeStageKind::Alternatives:
      case NativeStageKind::Fallbacks:
      case NativeStageKind::Merger: {
        mtc::ContainerBase::pointer container;
        if (stage.kind == NativeStageKind::SerialContainer) container = std::make_unique<mtc::SerialContainer>(stage.name);
        else if (stage.kind == NativeStageKind::Alternatives) container = std::make_unique<mtc::Alternatives>(stage.name);
        else if (stage.kind == NativeStageKind::Fallbacks) container = std::make_unique<mtc::Fallbacks>(stage.name);
        else {
          container = std::make_unique<mtc::Merger>(stage.name);
          container->setProperty("time_parameterization",
              trajectory_processing::TimeParameterizationPtr(std::make_shared<MergeTiming>(velocity, acceleration)));
        }
        container->setProperty("group", group_name);
        for (const auto& child : stage.children) container->add(make(child, group_name));
        return container;
      }
    }
    throw std::logic_error("Unsupported native MTC stage");
  }
};

moveit_msgs::msg::PlanningScene empty_scene_diff() {
  moveit_msgs::msg::PlanningScene result;
  result.is_diff = result.robot_state.is_diff = true;
  return result;
}

// Replay only the explicitly authored edit against the latest scene. Native
// scene snapshots also contain joint positions, inherited geometry and private
// keepouts, none of which may replace live state during execution.
moveit_msgs::msg::PlanningScene apply_scene_edit(planning_scene::PlanningScenePtr& scene,
                                               const NativeStageSpec& stage, bool tray_drop) {
  auto changed = scene->diff();
  auto result = empty_scene_diff();
  if (stage.operation == "attach" || stage.operation == "detach") {
    const bool attach = stage.operation == "attach";
    const auto* body = changed->getCurrentState().hasAttachedBody(stage.object)
        ? changed->getCurrentState().getAttachedBody(stage.object) : nullptr;
    require(attach ? changed->getWorld()->hasObject(stage.object) : body && body->getAttachedLinkName() == stage.link,
            "Authored " + stage.operation + " object is unavailable at this stage: " + stage.object);
    moveit_msgs::msg::AttachedCollisionObject attachment;
    attachment.object.id = stage.object;
    attachment.link_name = stage.link;
    attachment.object.operation = attach ? moveit_msgs::msg::CollisionObject::ADD : moveit_msgs::msg::CollisionObject::REMOVE;
    require(changed->processAttachedCollisionObjectMsg(attachment), "Failed authored " + stage.operation + ": " + stage.object);
    moveit_msgs::msg::PlanningScene native_diff;
    changed->getPlanningSceneDiffMsg(native_diff);
    for (auto object : native_diff.robot_state.attached_collision_objects)
      if (object.object.id == stage.object) {
        object.link_name = stage.link;
        result.robot_state.attached_collision_objects.push_back(std::move(object));
      }
    if (tray_drop && !attach) {
      remove_dropped_box(changed, result, stage.object);
    } else {
      for (const auto& object : native_diff.world.collision_objects)
        if (object.id == stage.object) result.world.collision_objects.push_back(object);
    }
  } else {
    auto& acm = changed->getAllowedCollisionMatrixNonConst();
    acm.setEntry(stage.object, stage.links, stage.operation == "allow_collision");
    auto public_acm = acm;
    std::vector<std::string> names;
    public_acm.getAllEntryNames(names);
    for (const auto& name : names)
      if (name.rfind("__mtc_private_keepout_", 0) == 0) public_acm.removeEntry(name);
    public_acm.getMessage(result.allowed_collision_matrix);
    auto& matrix = result.allowed_collision_matrix;
    for (size_t i = matrix.default_entry_names.size(); i-- > 0;)
      if (matrix.default_entry_names[i].rfind("__mtc_private_keepout_", 0) == 0) {
        matrix.default_entry_names.erase(matrix.default_entry_names.begin() + i);
        matrix.default_entry_values.erase(matrix.default_entry_values.begin() + i);
      }
  }
  scene = std::move(changed);
  return result;
}

void normalize_native_timing(trajectory_msgs::msg::JointTrajectory& path) {
  std::vector<trajectory_msgs::msg::JointTrajectoryPoint> points;
  points.reserve(path.points.size());
  for (auto& point : path.points) {
    if (!points.empty() && point.time_from_start == points.back().time_from_start) {
      // TOTG can append the exact endpoint twice when its sample interval lands
      // on the total duration. ROS nanosecond serialization then makes the two
      // timestamps equal. Keep the final endpoint derivatives, without changing
      // any motion or accepting different positions at the same time.
      const auto& previous = points.back().positions;
      require(previous.size() == point.positions.size() &&
              std::equal(previous.begin(), previous.end(), point.positions.begin(),
                         [](double a, double b) { return std::isfinite(a) && std::isfinite(b) && std::abs(a - b) <= 1e-10; }),
              "Native trajectory has different positions at the same time");
      points.back() = std::move(point);
    } else points.push_back(std::move(point));
  }
  path.points = std::move(points);
}

}  // namespace

// RViz can inspect and retrieve the most recent native solution. Its robot
// model, solver resources and introspection service share the same lifetime.
struct MotionContext::NativeMtcPreview {
  explicit NativeMtcPreview(bool introspect) : task("", introspect) {}
  std::shared_ptr<PlanningContext> planning;
  mtc::Task task;
};

std::string MotionContext::native_plan_readiness_error() const {
  if (unresolved() || recovery_required()) return "Runtime blocked pending operator reconciliation";
  if (!scene_client_->service_is_ready()) return "Planning scene service unavailable";
  if (!config_list_->service_is_ready() || !config_get_->service_is_ready()) return "MoveIt configuration unavailable";
  const auto planning = current_planning_context();
  std::lock_guard<std::mutex> lock(mutex_);
  if (!fresh_measured_locked()) return "Fresh measured joint feedback unavailable";
  try {
    measured_positions(measured_, planning ? planning->model : nullptr);
  } catch (const std::invalid_argument& error) {
    return error.what();
  }
  return {};
}

namespace {
using K = NativeStageKind;
bool entry_graph(const NativeMtcSpec& spec) {
  const auto& s = spec.stages;
  return spec.vision_backend.empty() && s.size()==3 &&
      (s[0].kind==K::CurrentState || (s[0].kind==K::FixedState && s[0].target=="current")) &&
      s[1].kind==K::Connect && s[2].kind==K::ComputeIK && s[2].group==spec.group &&
      s[2].children.size()==1 && s[2].children[0].kind==K::GeneratePose &&
      s[2].children[0].pose_frame=="world";
}
// A linked bed return can end at the next task's exact camera target.
// Resolve that target again in the live printer frame. A different graph,
// changed registration or a different goal takes the usual planning path.
bool at_printer_view(const NativeMtcSpec& spec, planning_scene::PlanningScene& scene) {
  const auto& stages = spec.stages;
  if (!spec.vision_backend.empty() || stages.size() != 3 || stages[0].kind != K::CurrentState ||
      stages[1].kind != K::Connect || stages[2].kind != K::ComputeIK || stages[2].group != spec.group ||
      stages[2].children.size() != 1 || stages[2].children.front().kind != K::GeneratePose)
    return false;
  const auto& view = stages[2];
  const auto& pose = view.children.front();
  const auto side = spec.group.substr(0, spec.group.find('_'));
  if (pose.monitor != stages[0].id || pose.pose_frame != "ax4lab_printer_" + side + "_fixed" ||
      view.ik_frame != side + "_camera_color_optical_frame" ||
      !scene.getRobotModel()->hasLinkModel(view.ik_frame) || !scene.knowsFrameTransform(pose.pose_frame))
    return false;
  auto& state = scene.getCurrentStateNonConst();
  state.update();
  const auto actual = scene.getFrameTransform(pose.pose_frame).inverse() * state.getGlobalLinkTransform(view.ik_frame);
  const auto& q = pose.quaternion_xyzw;
  const Eigen::Quaterniond goal(q[3], q[0], q[1], q[2]);
  return (actual.translation() - Eigen::Map<const Eigen::Vector3d>(pose.xyz_m.data())).norm() <= .001 &&
         goal.angularDistance(Eigen::Quaterniond(actual.linear())) <= .005;
}

MotionRequest hint_request(const Json& data) {
  MotionRequest request;
  request.kind=MotionKind::MtcTask;
  request.node_id=data.at("node");
  request.mtc_task_spec=data.at("spec");
  request.velocity=data.at("velocity");
  request.acceleration=data.at("acceleration");
  require(identifier(request.node_id) && request.velocity>0 && request.velocity<=1 &&
          request.acceleration>0 && request.acceleration<=1, "Invalid native planning hint");
  request.operation="run";
  return request;
}
}  // namespace

void MotionContext::join_prime(const MotionRequest* consumer) {
  if(!priming_.valid()) return;
  if(consumer && consumer->mtc_task_spec!=priming_spec_) cancel_prime_=true;
  auto plan=priming_.get();
  if(plan && !cancel_prime_) {
    const auto key=plan->request.mtc_task_spec;
    prepared_native_.insert_or_assign(key,std::move(*plan));
  }
}

void MotionContext::stop_prime() {
  cancel_prime_=true;
  if(priming_.valid()) priming_.wait();
}

void MotionContext::start_prime(const MotionRequest& request,const JointValues& endpoint) {
  if(simulation || priming_.valid()) return;
  cancel_prime_=false;
  priming_spec_=request.mtc_task_spec;
  priming_=std::async(std::launch::async,[this,request,endpoint]() -> std::optional<NativePlan> {
    const auto began=std::chrono::steady_clock::now();
    try {
      NativePlan plan;
      plan_native_task(request,cancel_prime_,&plan,endpoint);
      if(!cancel_prime_ && !plan.goal.solution.sub_trajectory.empty()) {
        RCLCPP_INFO(node_->get_logger(),"Native preplan ready node=%s elapsed_s=%.3f",
            request.node_id.c_str(),std::chrono::duration<double>(std::chrono::steady_clock::now()-began).count());
        return plan;
      }
    } catch(const std::exception& e) {
      if(!cancel_prime_) RCLCPP_INFO(node_->get_logger(),"Native preplan skipped node=%s: %s",
                                     request.node_id.c_str(),e.what());
    }
    return std::nullopt;
  });
}

void MotionContext::prime_idle() {
  const char* path=std::getenv("REBOT_NATIVE_HINTS");
  if(!path || simulation || !ready() || !native_plan_readiness_error().empty()) return;
  try {
    if(priming_.valid() && priming_.wait_for(0s)!=std::future_status::ready) return;
    join_prime();
    const auto version=std::to_string(std::filesystem::last_write_time(path).time_since_epoch().count());
    if(version!=hints_version_) {
      hints_version_=version;
      idle_index_=0;
      prepared_native_.clear();
    }
    if(idle_index_>=2) return;
    // At most one observation per arm per idle period. Hints have no
    // authority to dispatch and are only matched by exact authored spec.
    std::set<std::string> arms;
    const auto hints=Json::parse(std::ifstream(path));
    for(const auto& data:hints) {
      if(data.at("transfer")!="") continue;
      auto request=hint_request(data);
      const auto spec=parse_native_mtc_spec(request.mtc_task_spec);
      if(!entry_graph(spec) || !arms.insert(spec.group).second || arms.size()<=idle_index_) continue;
      ++idle_index_;
      start_prime(request,{});
      return;
    }
    idle_index_=2;
  } catch(const std::exception& e) {
    idle_index_=2;
    RCLCPP_DEBUG(node_->get_logger(),"No native entry hint: %s",e.what());
  }
}

void MotionContext::prime_successor(const MotionRequest& transfer,const JointValues& endpoint) {
  const char* path=std::getenv("REBOT_NATIVE_HINTS");
  if(!path || simulation || endpoint.empty()) return;
  try {
    const auto hints=Json::parse(std::ifstream(path));
    for(const auto& data:hints) {
      if(data.at("transfer")!=transfer.node_id || data.at("task")!=transfer.task_id ||
          data.at("revision")!=transfer.revision) continue;
      auto request=hint_request(data);
      if(!release_graph(parse_native_mtc_spec(request.mtc_task_spec),transfer.transfer_arm)) continue;
      request.tray_arm=tray_destination(transfer);
      start_prime(request,endpoint);
      return;
    }
  } catch(const std::exception& e) {
    RCLCPP_DEBUG(node_->get_logger(),"No native successor hint: %s",e.what());
  }
}

std::string MotionContext::plan_native_task(const MotionRequest& request, const std::atomic_bool& stop,
                                            NativePlan* prepared, const JointValues& endpoint) {
  if (stop) return {};
  const auto spec = parse_native_mtc_spec(request.mtc_task_spec);
  const bool tray_drop = tray_release(spec, request.tray_arm);
  require(request.operation == "plan" || request.operation == "run", "Invalid MTC task operation");
  const bool run = request.operation == "run";
  if (prepared) {
    const auto side = spec.group.substr(0, spec.group.find('_'));
    require(run && (endpoint.empty() ? entry_graph(spec) : release_graph(spec,side)),
            "Only a static observation or a release at a taught endpoint can be prepared");
  }
  if (run) {
    require(!simulation, "MTC run requires the physical planning runtime");
    require(native_starts_with_current(spec.stages), "MTC run must begin with CurrentState or FixedState(current)");
    const auto error = readiness_error();
    require(error.empty(), error);
  }
  const auto readiness = native_plan_readiness_error();
  require(readiness.empty(), readiness);
  // Request the live world in parallel with the MoveIt configuration read.
  // Vision stages can change the world, so they still fetch after detection.
  std::optional<NativePlan> cached;
  if (run && !prepared) {
    auto item = prepared_native_.extract(request.mtc_task_spec);
    if (item) cached = std::move(item.mapped());
  }
  std::shared_ptr<moveit_msgs::msg::PlanningScene> environment;
  auto* snapshot_out = prepared || cached ? &environment : nullptr;
  const auto previous = current_planning_context();
  std::future<planning_scene::PlanningScenePtr> live_scene;
  if (run && previous && spec.vision_backend.empty()) {
    live_scene = std::async(std::launch::async, [this, previous, &stop, snapshot_out] {
      return request_scene(*previous, stop, snapshot_out);
    });
  }
  const auto planning = sync_planning_context(stop);
  if (live_scene.valid() && previous != planning) live_scene.get();
  const auto* group = planning->model->getJointModelGroup(spec.group);
  require(group != nullptr, "Unknown planning group: " + spec.group);
  std::set<const moveit::core::JointModelGroup*> commanded_arms{group};
  bool need_stage_ids = false;
  visit_stages(spec.stages, [&](const auto& stage) {
    need_stage_ids |= stage.kind == NativeStageKind::ModifyPlanningScene;
    if (!stage.group.empty() && stage.group.find("gripper") == std::string::npos) {
      const auto* selected = planning->model->getJointModelGroup(stage.group);
      require(selected, "Unknown planning group: " + stage.group);
      commanded_arms.insert(selected);
    }
  });
  std::optional<GraspCandidate> capture;
  if (!spec.vision_backend.empty()) {
    const auto arm = grasp_arm(spec.group);
    const auto tcp = arm + "_tcp";
    require(planning->model->hasLinkModel(tcp), "Visual MoveTo requires TCP link: " + tcp);
    const auto service = "/grasp_search/" + arm + "/mtc_detect/" + spec.vision_backend;
    const auto reply = grasp_service(service, 245s, stop);
    if (stop) return {};
    capture = parse_grasp_candidates(reply, arm).front();
    require(capture->backend == spec.vision_backend, "Grasp capture backend mismatch");
  }
  auto scene = live_scene.valid() && previous == planning ?
      live_scene.get() : request_scene(*planning, stop, snapshot_out);
  if (!scene) return {};

  auto snapshot = [&]() {
    std::lock_guard<std::mutex> lock(mutex_);
    require(fresh_measured_locked(), "Fresh measured joint feedback unavailable");
    auto measured = measured_positions(measured_, planning->model);
    JointPositions held;
    if (run) {
      require(std::chrono::steady_clock::now() - targets_received_ < 1s, "Retained targets are stale");
      const auto targets = measured_positions(targets_, nullptr);
      for (const auto* arm : commanded_arms)
        for (const auto& name : arm->getVariableNames()) {
          require(targets.count(name), "Retained arm target missing: " + name);
          held.emplace(name, targets.at(name));
        }
    }
    return std::make_pair(std::move(measured), std::move(held));
  };
  auto set_start = [model = planning->model](const planning_scene::PlanningScenePtr& target, const auto& sample) {
    auto& state = target->getCurrentStateNonConst();
    for (const auto* joint : model->getActiveJointModels())
      for (const auto& name : joint->getVariableNames())
        state.setVariablePosition(name, sample.first.at(name));
    for (const auto& [name, value] : sample.second) state.setVariablePosition(name, value);
    normalize_measured_gripper_start(state);
  };
  auto start = snapshot();
  for (const auto& [name,value] : endpoint) start.second.at(name)=value;
  set_start(scene, start);
  const auto keepouts = add_task_keepouts(scene, spec);
  if (run && !prepared && !keepouts && at_printer_view(spec, *scene)) {
    check_view_support(request, stop);
    return stop ? std::string{} : "MTC executed 4 stages for " + spec.group + " (already at printer view)";
  }

  if (cached) {
    const auto began = std::chrono::steady_clock::now();
    bool usable = false;
    try {
      require(cached->context.lock()==planning && cached->request.velocity==request.velocity &&
              cached->request.acceleration==request.acceleration, "configuration or scaling changed");
      require(cached->request.tray_arm==request.tray_arm, "release destination changed");
      require(environment && cached->environment, "missing planning scene");
      const auto change = preplan_scene_change(*cached->environment, *environment);
      require(change.empty(), change);
      auto current = scene->diff();
      size_t motions = 0, edits = 0;
      const auto side=spec.group.substr(0,spec.group.find('_'));
      const bool release=release_graph(spec,side);
      for(auto& part:cached->goal.solution.sub_trajectory) {
        if(stop) return {};
        require(part.trajectory.multi_dof_joint_trajectory.points.empty(),"unexpected multi-DOF trajectory");
        const auto& path=part.trajectory.joint_trajectory;
        if(!path.points.empty()) {
          const bool opening=release && motions==0;
          const auto moving=opening ? side+"_gripper" : spec.group;
          auto& state=current->getCurrentStateNonConst();
          require(path.points.front().positions.size()==path.joint_names.size(),"incomplete planned start");
          for(size_t i=0;i<path.joint_names.size();++i) {
            const auto delta=std::abs(state.getVariablePosition(path.joint_names[i])-path.points.front().positions[i]);
            require(delta<=(opening ? gripper_start_tolerance_m : 1e-5),
                    "start changed: "+path.joint_names[i]+" delta="+std::to_string(delta));
          }
          // A new encoder sample can move the passive arm or a finger.
          // Check the saved path against that live state before accepting it.
          require(!current->isStateColliding(state,moving),"live start is in collision");
          validate_arm_path(current,path,moving,stop);
          state.setVariablePositions(path.joint_names,path.points.back().positions);
          state.update();
          ++motions;
        }
        const auto edit=cached->edits.find(part.info.stage_id);
        if(edit!=cached->edits.end()) {
          require(release && motions==1 && edits==0,"unexpected scene edit");
          part.scene_diff=apply_scene_edit(current,edit->second,tray_drop);
          ++edits;
        }
      }
      require(motions==(release ? 2u : 1u) && edits==(release ? 1u : 0u),"incomplete preplanned motion");
      usable=true;
    } catch(const std::exception& e) {
      RCLCPP_INFO(node_->get_logger(),"Native preplan miss node=%s: %s",request.node_id.c_str(),e.what());
    }
    if (stop) return {};
    if (usable) {
      check_view_support(request,stop);
      if(stop)return {};
      const auto error=readiness_error();
      require(error.empty(),error);
      RCLCPP_INFO(node_->get_logger(),"Native preplan reused node=%s check_s=%.3f",request.node_id.c_str(),
          std::chrono::duration<double>(std::chrono::steady_clock::now()-began).count());
      // Dispatch failures must never fall back to a second motion.
      dispatch(cached->goal,stop);
      return stop ? std::string{} : "MTC executed 4 stages for "+spec.group+" (preplanned)";
    }
  }

  const auto joint = std::make_shared<mtc::solvers::JointInterpolationPlanner>();
  const auto cartesian = std::make_shared<mtc::solvers::CartesianPath>();
  const auto fingers = gripper_planner();
  mtc::solvers::PlannerInterfacePtr ompl;
  bool needs_ompl = false;
  visit_stages(spec.stages, [&](const auto& stage) { needs_ompl |= stage.solver == NativeSolver::Ompl; });
  if (needs_ompl) {
    // MoveTo and native MTC tasks share the preloaded pipeline. A temporary
    // OMPLInterface installs a process-global log handler; destroying that
    // interface with the preview leaves the older stored-pose planner calling
    // a freed handler on its next plan (ompl::msg::log / GoalLazySamples).
    // The preview retains PlanningContext, so both solver and model outlive it.
    ompl = planning->pipeline;
    require(static_cast<bool>(ompl), "Arm planning pipeline unavailable");
  }
  for (const auto& solver : std::vector<mtc::solvers::PlannerInterfacePtr>{joint, cartesian, ompl, fingers}) {
    if (!solver) continue;
    solver->setMaxVelocityScalingFactor(request.velocity);
    solver->setMaxAccelerationScalingFactor(request.acceleration);
  }

  auto preview = std::make_shared<NativeMtcPreview>(!run || need_stage_ids);
  preview->planning = planning;
  auto& task = preview->task;
  task.setName("MTC Task: " + request.node_id);
  task.setRobotModel(planning->model);
  task.setTimeout(30.);
  auto sync_current = [set_start, start, keepouts](const planning_scene::PlanningScenePtr& fetched) {
    set_start(fetched, start);
    if (keepouts) {
      for (const auto& id : keepouts->getWorld()->getObjectIds()) {
        const auto box = keepouts->getWorld()->getObject(id);
        fetched->getWorldNonConst()->addToObject(id, box->pose_, box->shapes_, box->shape_poses_);
        fetched->getAllowedCollisionMatrixNonConst().setDefaultEntry(id, false);
      }
      check_keepout_clearance(*keepouts, fetched->getCurrentState());
    }
  };
  StageBuilder builder{spec, scene, joint, ompl, cartesian, fingers, capture, sync_current,
                       request.velocity, request.acceleration, tray_drop, {}, {}};
  for (const auto& stage : spec.stages) {
    // An idle observation uses the exact snapshot recorded with the plan.
    // Do not let CurrentState fetch a different world behind the cache key.
    if (prepared && stage.kind == NativeStageKind::CurrentState) {
      auto fixed = stage;
      fixed.kind=NativeStageKind::FixedState;
      fixed.target="current";
      task.add(builder.make(fixed, spec.group));
    } else task.add(builder.make(stage, spec.group));
  }

  if (stop) return {};
  if (capture) capture->check_age();
  const auto callback = task.addTaskCallback([&](const mtc::Task&) { if (stop) task.preempt(); });
  const auto result = task.plan(1);
  task.eraseTaskCallback(callback);
  if (stop) return {};
  if (!result || task.solutions().empty()) {
    std::ostringstream details;
    task.explainFailure(details);
    throw std::runtime_error("MTC task planning failed: " + details.str());
  }

  const auto& solution = *task.solutions().front();
  moveit_task_constructor_msgs::msg::Solution solution_message;
  // Execution uses a live scene diff. Skip serializing the entire start world
  // and keep stage IDs only when needed to replay authored scene operations.
  if (run)
    solution.appendTo(solution_message, need_stage_ids ? &task.introspection() : nullptr);
  else
    solution.toMsg(solution_message, &task.introspection());
  for (auto& part : solution_message.sub_trajectory) normalize_native_timing(part.trajectory.joint_trajectory);
  std::map<uint32_t, const NativeStageSpec*> scene_edits;
  for (const auto& [stage, authored] : builder.scene_stages)
    scene_edits.emplace(std::as_const(task.introspection()).stageId(stage), authored);
  if (stop) return {};
  if (capture) capture->check_age();
  const auto description = std::to_string(builder.stages.size()) + " stages for " + spec.group;
  const auto has_motion = [](const auto& part) {
    return !part.trajectory.joint_trajectory.points.empty() ||
           !part.trajectory.multi_dof_joint_trajectory.points.empty();
  };
  if (!run) {
    moveit_msgs::msg::DisplayTrajectory display;
    display.model_id = planning->model->getName();
    display.trajectory_start = solution_message.start_scene.robot_state;
    for (const auto& part : solution_message.sub_trajectory)
      if (has_motion(part)) display.trajectory.push_back(part.trajectory);
    if (!display.trajectory.empty()) native_path_pub_->publish(display);
    task.introspection().publishSolution(solution);
    native_mtc_preview_ = std::move(preview);
    return "MTC planned " + description;
  }
  const auto& parts = solution_message.sub_trajectory;
  require(!scene_edits.empty() || std::any_of(parts.begin(), parts.end(), has_motion),
          "MTC run contains no trajectory or scene operation");
  if (prepared) {
    prepared->request=request;
    prepared->context=planning;
    prepared->environment=std::move(environment);
    for (auto& part:solution_message.sub_trajectory) part.scene_diff=empty_scene_diff();
    solution_message.start_scene=empty_scene_diff();
    prepared->goal.solution=std::move(solution_message);
    for (const auto& [id,edit]:scene_edits) prepared->edits.emplace(id,*edit);
    return {};
  }
  // Use the solution already produced by the authored MTC stages, as the
  // existing MoveTo executor does. Do not add a second planning-scene fetch,
  // encoder/retained-start comparison or sampled trajectory validation here.
  // Keep only authored scene operations in the public execution message.
  auto current = scene->diff();
  for (auto& part : solution_message.sub_trajectory) {
    if (stop) return {};
    const auto& path = part.trajectory.joint_trajectory;
    if (!path.points.empty()) {
      auto& cursor = current->getCurrentStateNonConst();
      cursor.setVariablePositions(path.joint_names, path.points.back().positions);
      cursor.update();
    }
    const auto edit = scene_edits.find(part.info.stage_id);
    part.scene_diff = edit == scene_edits.end() ? empty_scene_diff() : apply_scene_edit(current, *edit->second, tray_drop);
  }
  // Preserve the live world when the standard MTC execution action starts.
  solution_message.start_scene = empty_scene_diff();
  check_view_support(request,stop);
  if(stop)return {};
  if (capture) capture->check_age();
  const auto error = readiness_error();
  require(error.empty(), error);
  Execute::Goal goal;
  goal.solution = std::move(solution_message);
  dispatch(goal, stop);
  return stop ? std::string{} : "MTC executed " + description;
}
}  // namespace rebot_bt
