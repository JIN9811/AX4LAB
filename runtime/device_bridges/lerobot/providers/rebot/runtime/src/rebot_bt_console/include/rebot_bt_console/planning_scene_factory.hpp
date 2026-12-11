#pragma once
#include <moveit/planning_scene/planning_scene.hpp>
#include <stdexcept>
#include <list>
#include <mutex>
#include <tuple>
namespace rebot_bt {
class PlanningSceneFactory {
  static auto environment(const moveit_msgs::msg::PlanningScene& message) {
    return std::tie(message.name,message.robot_model_name,message.fixed_frame_transforms,
                    message.allowed_collision_matrix,message.link_padding,message.link_scale,
                    message.object_colors,message.world,message.is_diff);
  }
public:
  // Keep the empty model's collision geometry alive across per-leaf workers.
  // FCL geometry caches are thread-local: constructing a fresh scene in each
  // worker rebuilds the same robot BVHs. Scene diffs share those immutable BVHs.
  explicit PlanningSceneFactory(const moveit::core::RobotModelConstPtr& model)
    :seed_(std::make_shared<planning_scene::PlanningScene>(model)){}
  planning_scene::PlanningScenePtr create(const moveit_msgs::msg::PlanningScene& message) const {
    if(message.is_diff)throw std::runtime_error("Expected complete current planning scene");
    std::lock_guard<std::mutex> lock(mutex_);
    for(auto it=snapshots_.begin();it!=snapshots_.end();++it) {
      if(it->message==message) {
        snapshots_.splice(snapshots_.begin(),snapshots_,it);
        return snapshots_.front().scene->diff();
      }
    }
    planning_scene::PlanningScenePtr scene;
    if(!message.robot_state.is_diff) {
      for(const auto& snapshot:snapshots_) {
        if(environment(snapshot.message)==environment(message)) {
          // Only state differs. Retain immutable world BVHs, but replace the
          // entire robot state (including removed/changed attachments).
          scene=snapshot.scene->diff();
          scene->setCurrentState(message.robot_state);
          // Repeated state changes must not retain an unbounded parent chain.
          scene->decoupleParent();
          break;
        }
      }
    }
    if(!scene) {
      scene=seed_->diff();
      if(!scene->setPlanningSceneMsg(message))throw std::runtime_error("Cannot apply current planning scene");
    }
    // Every non-state field is compared exactly, not by revision or rounded
    // pose. Changed geometry, ACM, transforms, padding or removals reconstruct
    // the full scene. Callers receive private copy-on-write diffs.
    snapshots_.push_front({message,scene});
    if(snapshots_.size()>2)snapshots_.pop_back();
    return scene->diff();
  }
private:
  planning_scene::PlanningSceneConstPtr seed_;
  struct Snapshot {
    moveit_msgs::msg::PlanningScene message;
    planning_scene::PlanningSceneConstPtr scene;
  };
  mutable std::list<Snapshot> snapshots_;
  mutable std::mutex mutex_;
};
}
