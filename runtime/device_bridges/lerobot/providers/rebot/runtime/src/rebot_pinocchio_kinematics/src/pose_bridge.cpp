// Relative target pose -> bounded Pinocchio IK -> joint position target.
// This node only accepts the project's GenericSystem mock description.
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <geometry_msgs/msg/pose_stamped.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/robot_state/robot_state.hpp>
#include <moveit/kinematics_base/kinematics_base.hpp>
#include <tf2_eigen/tf2_eigen.hpp>
#include <array>
#include <map>
#include <set>

class PoseBridge {
  using Target=geometry_msgs::msg::PoseStamped;
  using JointState=sensor_msgs::msg::JointState;
  rclcpp::Node::SharedPtr node_;
  robot_model_loader::RobotModelLoader loader_;
  moveit::core::RobotModelPtr model_;
  moveit::core::RobotState state_;
  rclcpp::Subscription<JointState>::SharedPtr feedback_;
  std::array<rclcpp::Subscription<Target>::SharedPtr,2> inputs_;
  std::array<rclcpp::Publisher<JointState>::SharedPtr,2> outputs_;
  std::array<const moveit::core::JointModelGroup*,2> groups_;
  std::array<kinematics::KinematicsBaseConstPtr,2> solvers_;
  std::array<rclcpp::Time,2> feedback_stamp_;
  static constexpr double max_age=.1;
  double command_duration_;
  const std::array<std::string,2> sides_{{"left","right"}};

  bool fresh(const rclcpp::Time& stamp) const {
    const double age=(node_->now()-stamp).seconds();
    return age>=-.03 && age<=max_age;
  }
  void feedback(const JointState& msg) {
    if(msg.name.size()!=msg.position.size() || !fresh(rclcpp::Time(msg.header.stamp)))return;
    std::map<std::string,double> values;
    for(size_t i=0;i<msg.name.size();++i)
      if(!std::isfinite(msg.position[i]) || !values.emplace(msg.name[i],msg.position[i]).second)return;
    for(size_t side=0;side<2;++side) {
      std::vector<double> q;bool valid=true;
      for(const auto& name:groups_[side]->getVariableNames()) {
        auto found=values.find(name);
        if(found==values.end()) {valid=false;break;}
        const auto& b=model_->getVariableBounds(name);
        if(found->second<b.min_position_-1e-9 || found->second>b.max_position_+1e-9) {valid=false;break;}
        q.push_back(std::clamp(found->second,b.min_position_,b.max_position_));
      }
      if(valid && rclcpp::Time(msg.header.stamp)>=feedback_stamp_[side]) {
        state_.setJointGroupPositions(groups_[side],q);
        feedback_stamp_[side]=msg.header.stamp;
      }
    }
    state_.update();
  }
  void command(size_t side,const Target& msg) {
    JointState target;
    target.header=msg.header;
    target.name=groups_[side]->getActiveJointModelNames();
    auto send=[&](){outputs_[side]->publish(target);};
    if(!fresh(rclcpp::Time(msg.header.stamp)) || !fresh(feedback_stamp_[side]) ||
       msg.header.frame_id!=sides_[side]+"_base_link") {send();return;}
    std::vector<double> seed, result, limits;
    state_.copyJointGroupPositions(groups_[side],seed);
    for(const auto& name:target.name) {
      const auto& bound=model_->getVariableBounds(name);
      if(!bound.velocity_bounded_ || bound.max_velocity_<=0) {send();return;}
      limits.push_back(bound.max_velocity_*command_duration_);
    }
    kinematics::KinematicsQueryOptions options;
    options.return_approximate_solution=true;
    moveit_msgs::msg::MoveItErrorCodes error;
    if(solvers_[side]->searchPositionIK(msg.pose,seed,solvers_[side]->getDefaultTimeout(),limits,result,error,options) && result.size()==seed.size()) {
      for(size_t i=0;i<result.size();++i) {
        const auto& bound=model_->getVariableBounds(target.name[i]);
        if(!std::isfinite(result[i]) || result[i]<bound.min_position_ || result[i]>bound.max_position_ ||
           std::abs(result[i]-seed[i])>limits[i]+1e-9) {send();return;}
      }
      target.position=std::move(result);
    }
    send();
  }
public:
  explicit PoseBridge(const rclcpp::Node::SharedPtr& node):node_(node),loader_(node),model_(loader_.getModel()),
      state_(model_),feedback_stamp_{{rclcpp::Time(0,0,RCL_ROS_TIME),rclcpp::Time(0,0,RCL_ROS_TIME)}} {
    const auto xml=node_->get_parameter("robot_description").as_string();
    // No motor transport exists here; additionally reject a non-mock launch.
    size_t count=0,offset=0;
    while((offset=xml.find("<plugin>mock_components/GenericSystem</plugin>",offset))!=std::string::npos){++count;++offset;}
    if(count!=2)throw std::runtime_error("Pose IK bridge requires two GenericSystem mock arms");
    // Match the duration used by the supervisor's position trajectory. The
    // 100Hz timer period is not the time allowed to execute each trajectory.
    command_duration_=node_->get_parameter("command_duration_s").as_double();
    if(!std::isfinite(command_duration_) || command_duration_<=0 || command_duration_>max_age)
      throw std::runtime_error("command_duration_s must be positive and no greater than feedback max age");
    state_.setToDefaultValues();state_.update();
    for(size_t i=0;i<2;++i) {
      groups_[i]=model_->getJointModelGroup(sides_[i]+"_arm");
      if(!groups_[i])throw std::runtime_error("arm group missing");
      solvers_[i]=groups_[i]->getSolverInstance();
      if(!solvers_[i] || solvers_[i]->getJointNames()!=groups_[i]->getActiveJointModelNames())
        throw std::runtime_error("IK solver or joint order invalid");
      outputs_[i]=node_->create_publisher<JointState>("/"+sides_[i]+"/ik_targets",1);
      inputs_[i]=node_->create_subscription<Target>("/"+sides_[i]+"/target_pose",1,
        [this,i](Target::ConstSharedPtr msg){command(i,*msg);});
    }
    feedback_=node_->create_subscription<JointState>("/joint_states",rclcpp::SensorDataQoS(),
      [this](JointState::ConstSharedPtr msg){feedback(*msg);});
    RCLCPP_INFO(node_->get_logger(),"MOCK: relative target pose -> Pinocchio IK -> joint positions; no Servo prediction");
  }
};
int main(int argc,char** argv) {
  rclcpp::init(argc,argv);
  auto node=rclcpp::Node::make_shared("pinocchio_pose_bridge",rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
  try {PoseBridge bridge(node);rclcpp::spin(node);}
  catch(const std::exception& e){RCLCPP_FATAL(node->get_logger(),"%s",e.what());rclcpp::shutdown();return 1;}
  rclcpp::shutdown();return 0;
}
