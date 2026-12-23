// Validate one atomic dual-arm + gripper proposal before host motor output.
// Protocol: JointState with 16 start/<joint> and 16 goal/<joint> positions;
// source stamp is the host acquisition time, frame_id is a request nonce.
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/planning_scene/planning_scene.hpp>
#include <map>
#include <cmath>
#include <array>
#include "home_contact_policy.hpp"

int main(int argc,char**argv) {
  rclcpp::init(argc,argv);
  auto node=rclcpp::Node::make_shared("hardware_collision_guard",rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
  robot_model_loader::RobotModelLoader loader(node);
  auto model=loader.getModel();planning_scene::PlanningScene scene(model);
  using JS=sensor_msgs::msg::JointState;
  auto out=node->create_publisher<JS>("/hardware/checked_pair",1);
  std::vector<std::string> names;
  for(auto s:{"left","right"}) {
    for(int i=1;i<=6;++i)names.push_back(std::string(s)+"_joint"+std::to_string(i));
    for(int i=1;i<=2;++i)names.push_back(std::string(s)+"_gripper_joint"+std::to_string(i));
  }
  auto sub=node->create_subscription<JS>("/hardware/proposed_pair",1,[&](JS::ConstSharedPtr msg){
    JS reply;reply.header=msg->header;
    auto reject=[&](){out->publish(reply);};
    const auto age=(node->now()-rclcpp::Time(msg->header.stamp)).seconds();
    if(age<0 || age>.1 || msg->name.size()!=32 || msg->position.size()!=32){reject();return;}
    std::map<std::string,double> v;
    for(size_t i=0;i<32;++i)
      if(!std::isfinite(msg->position[i]) || !v.emplace(msg->name[i],msg->position[i]).second){reject();return;}
    for(const auto& name:names) {
      if(!v.count("start/"+name) || !v.count("goal/"+name)){reject();return;}
      const auto& b=model->getVariableBounds(name);double a=v["start/"+name],z=v["goal/"+name];
      // Sensor observations and a hold at that exact value are not new goals.
      // Every changed target must satisfy the original command bounds.
      if(z!=a && (z<b.min_position_ || z>b.max_position_)){reject();return;}
    }
    auto state=scene.getCurrentState();
    for(const auto& name:names)state.setVariablePosition(name,v["start/"+name]);
    state.update();const auto initial=home_contact::depths(scene,state);
    // Independent progress for each arm and each gripper, not only a synchronized
    // diagonal. This remains discrete model checking, not continuous safety proof.
    std::array<int,4> steps{{0,0,0,0}};
    for(size_t i=0;i<names.size();++i) {
      if(v["goal/"+names[i]]!=v["start/"+names[i]])steps[i<6?0:i<8?2:i<14?1:3]=2;
    }
    for(int la=0;la<=steps[0];++la)for(int ra=0;ra<=steps[1];++ra)
    for(int lg=0;lg<=steps[2];++lg)for(int rg=0;rg<=steps[3];++rg) {
      for(size_t i=0;i<names.size();++i) {
        int phase=i<6?la:i<8?lg:i<14?ra:rg;
        const auto& name=names[i];double a=v["start/"+name],z=v["goal/"+name];
        state.setVariablePosition(name,a+(z-a)*phase/2.);
      }
      state.update();
      if(!home_contact::allowed(initial,home_contact::depths(scene,state))){reject();return;}
    }
    if((node->now()-rclcpp::Time(msg->header.stamp)).seconds()>.1){reject();return;}
    out->publish(*msg);
  });
  rclcpp::spin(node);rclcpp::shutdown();return 0;
}
