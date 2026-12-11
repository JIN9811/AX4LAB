#include "transit_clearance.hpp"
#include <pluginlib/class_loader.hpp>
#include <pluginlib/class_list_macros.hpp>

namespace rebot_pinocchio_kinematics {
class ClearanceOMPLPlanner : public planning_interface::PlannerManager {
public:
  bool initialize(const moveit::core::RobotModelConstPtr& model,const rclcpp::Node::SharedPtr& node,
                  const std::string& parameter_namespace) override {
    node_=node;transit_clearance::settings(node_);
    loader_=std::make_unique<pluginlib::ClassLoader<planning_interface::PlannerManager>>("moveit_core","planning_interface::PlannerManager");
    ompl_=loader_->createSharedInstance("ompl_interface/OMPLPlanner");
    if(!ompl_->initialize(model,node,parameter_namespace))return false;
    config_settings_=ompl_->getPlannerConfigurations();return true;
  }
  std::string getDescription() const override {return "OMPL with transit clearance";}
  bool canServiceRequest(const planning_interface::MotionPlanRequest& request) const override {return ompl_->canServiceRequest(request);}
  void getPlanningAlgorithms(std::vector<std::string>& algorithms) const override {ompl_->getPlanningAlgorithms(algorithms);}
  void setPlannerConfigurations(const planning_interface::PlannerConfigurationMap& configurations) override {
    ompl_->setPlannerConfigurations(configurations);config_settings_=ompl_->getPlannerConfigurations();
  }
  planning_interface::PlanningContextPtr getPlanningContext(const planning_scene::PlanningSceneConstPtr& scene,
      const planning_interface::MotionPlanRequest& request,moveit_msgs::msg::MoveItErrorCodes& error) const override {
    try {
      return ompl_->getPlanningContext(transit_clearance::withPolicy(scene,request,transit_clearance::settings(node_)),request,error);
    } catch(const std::exception& e) {
      RCLCPP_ERROR(node_->get_logger(),"Transit clearance setup failed: %s",e.what());
      error.val=moveit_msgs::msg::MoveItErrorCodes::INVALID_MOTION_PLAN;return {};
    }
  }
private:
  rclcpp::Node::SharedPtr node_;
  std::unique_ptr<pluginlib::ClassLoader<planning_interface::PlannerManager>> loader_;
  planning_interface::PlannerManagerPtr ompl_;
};
}
PLUGINLIB_EXPORT_CLASS(rebot_pinocchio_kinematics::ClearanceOMPLPlanner,planning_interface::PlannerManager)
