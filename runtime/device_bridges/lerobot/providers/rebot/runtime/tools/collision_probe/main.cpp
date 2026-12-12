#include <fstream>
#include <iostream>
#include <cmath>
#include <Eigen/SVD>
#include <rclcpp/rclcpp.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/planning_scene/planning_scene.hpp>

std::string read(const char* path) {
  std::ifstream f(path);
  if (!f) throw std::runtime_error("Cannot read model");
  return {std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>()};
}
int main(int argc, char** argv) {
  if(argc!=3) return 2;
  rclcpp::init(argc,argv);
  auto node=rclcpp::Node::make_shared("collision_probe");
  robot_model_loader::RobotModelLoader::Options options(read(argv[1]),read(argv[2]));
  options.load_kinematics_solvers=false;
  robot_model_loader::RobotModelLoader loader(node, options);
  planning_scene::PlanningScene scene(loader.getModel());
  auto &state=scene.getCurrentStateNonConst();
  state.setToDefaultValues();
  for (auto side:{"left", "right"}) {
    state.setToDefaultValues(loader.getModel()->getJointModelGroup(std::string(side)+"_arm"), "seeed_demo");
    state.setVariablePosition(std::string(side)+"_gripper_joint1",0.025);
  }
  state.update();
  bool ready_ok = true;
  for (auto side : {"left", "right"}) {
    const auto* group = loader.getModel()->getJointModelGroup(std::string(side) + "_arm");
    Eigen::MatrixXd jacobian;
    state.getJacobian(group, loader.getModel()->getLinkModel(std::string(side) + "_tcp"),
                      Eigen::Vector3d::Zero(), jacobian);
    const auto singular = Eigen::JacobiSVD<Eigen::MatrixXd>(jacobian).singularValues().eval();
    const double condition = singular[0] / singular[singular.size() - 1];
    std::cout << side << " ready Jacobian condition " << condition << " (must be <17)\n";
    ready_ok = ready_ok && std::isfinite(condition) && condition < 17.0;
  }
  collision_detection::DistanceRequest req;
  req.acm=&scene.getAllowedCollisionMatrix();
  req.type=collision_detection::DistanceRequestType::ALL;
  req.distance_threshold=0.02;
  collision_detection::DistanceResult res;
  scene.getCollisionEnv()->distanceSelf(req,res,state);
  std::cout<<"minimum "<<res.minimum_distance.distance<<" "<<res.minimum_distance.link_names[0]<<" "<<res.minimum_distance.link_names[1]<<"\n";
  for (auto &pair:res.distances) for(auto &d:pair.second)
    std::cout<<d.distance<<" "<<d.link_names[0]<<" "<<d.link_names[1]<<"\n";
  rclcpp::shutdown();
  return ready_ok && res.minimum_distance.distance > 0.005 ? 0 : 1;
}
