#include "transit_clearance.hpp"
#include "curobo_proposal.hpp"
#include <cstdlib>
#include <mutex>
#include <pluginlib/class_loader.hpp>
#include <pluginlib/class_list_macros.hpp>

namespace rebot_pinocchio_kinematics {
class ClearanceOMPLPlanner : public planning_interface::PlannerManager {
public:
  bool initialize(const moveit::core::RobotModelConstPtr& model,const rclcpp::Node::SharedPtr& node,
                  const std::string& parameter_namespace) override {
    node_=node;transit_clearance::settings(node_);
    model_=model;
    namespace_=parameter_namespace;
    const auto* mode=std::getenv("REBOT_OMPL_MODE");
    lazy_=std::string(node_->get_name())=="graspnet_pick_planner" && mode && std::string(mode)=="lazy";
    if(!lazy_)config_settings_=ompl()->getPlannerConfigurations();
    return true;
  }
  std::string getDescription() const override {return "OMPL with transit clearance";}
  bool canServiceRequest(const planning_interface::MotionPlanRequest& request) const override {
    return isProposal(request) || ompl()->canServiceRequest(request);
  }
  void getPlanningAlgorithms(std::vector<std::string>& algorithms) const override {
    ompl()->getPlanningAlgorithms(algorithms);
  }
  void setPlannerConfigurations(const planning_interface::PlannerConfigurationMap& configurations) override {
    ompl()->setPlannerConfigurations(configurations);config_settings_=ompl()->getPlannerConfigurations();
  }
  planning_interface::PlanningContextPtr getPlanningContext(const planning_scene::PlanningSceneConstPtr& scene,
      const planning_interface::MotionPlanRequest& request,moveit_msgs::msg::MoveItErrorCodes& error) const override {
    try {
      if(isProposal(request)) {
        error.val=moveit_msgs::msg::MoveItErrorCodes::SUCCESS;
        return std::make_shared<ProposalContext>(
            transit_clearance::withPolicy(scene,request,transit_clearance::settings(node_)),request);
      }
      return ompl()->getPlanningContext(transit_clearance::withPolicy(scene,request,transit_clearance::settings(node_)),request,error);
    } catch(const std::exception& e) {
      RCLCPP_ERROR(node_->get_logger(),"Transit clearance setup failed: %s",e.what());
      error.val=moveit_msgs::msg::MoveItErrorCodes::INVALID_MOTION_PLAN;return {};
    }
  }
private:
  bool isProposal(const planning_interface::MotionPlanRequest& request) const {
    return request.planner_id=="RebotCuRobo" && std::string(node_->get_name())=="graspnet_pick_planner";
  }
  // Never unload a plugin underneath a live planning context. In lazy mode
  // initialize the original planner once, on the first non-GPU request.
  const planning_interface::PlannerManagerPtr& ompl() const {
    std::call_once(loaded_,[this]{
      auto loader=std::make_unique<pluginlib::ClassLoader<planning_interface::PlannerManager>>(
          "moveit_core","planning_interface::PlannerManager");
      auto planner=loader->createSharedInstance("ompl_interface/OMPLPlanner");
      if(!planner->initialize(model_,node_,namespace_))
        throw std::runtime_error("OMPL initialization failed");
      loader_=std::move(loader);
      ompl_=std::move(planner);
      RCLCPP_DEBUG(node_->get_logger(),"OMPL backend loaded (lazy=%d)",int(lazy_));
    });
    return ompl_;
  }
  rclcpp::Node::SharedPtr node_;
  moveit::core::RobotModelConstPtr model_;
  std::string namespace_;
  bool lazy_=false;
  mutable std::once_flag loaded_;
  mutable std::unique_ptr<pluginlib::ClassLoader<planning_interface::PlannerManager>> loader_;
  mutable planning_interface::PlannerManagerPtr ompl_;
};
}
PLUGINLIB_EXPORT_CLASS(rebot_pinocchio_kinematics::ClearanceOMPLPlanner,planning_interface::PlannerManager)
