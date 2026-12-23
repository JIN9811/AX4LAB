// Offline regression for the default callback group being busy during home planning.
// This process remaps the test subscription to a private, non-hardware topic.
#include <atomic>
#include <chrono>
#include <fstream>
#include <future>
#include <iostream>
#include <limits>
#include <thread>
#include <sensor_msgs/msg/joint_state.hpp>
#include <rclcpp/rclcpp.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/planning_scene/planning_scene.hpp>
#include <moveit/planning_interface/planning_request_adapter.hpp>
#include <pluginlib/class_loader.hpp>
using namespace std::chrono_literals;
using Error=moveit_msgs::msg::MoveItErrorCodes;
using Frame=sensor_msgs::msg::JointState;
static std::string read(const char* path) {
  std::ifstream f(path); if (!f) throw std::runtime_error("missing model");
  return {std::istreambuf_iterator<char>(f), {}};
}
static void check(bool test,const std::string& why) { if (!test) throw std::runtime_error(why); }

int main(int argc,char** argv) {
  if (argc!=3) return 2;
  rclcpp::init(0,nullptr);
  int result=0;
  try {
    auto opts=rclcpp::NodeOptions().use_global_arguments(false).arguments(
      {"--ros-args","-r","/hardware/accepted_targets:=~/fixture_only"});
    auto n=rclcpp::Node::make_shared("isolated_hold_stream_test",opts);
    n->declare_parameter("planning_hold_start",true);
    n->declare_parameter("planning_physical_execution",true);
    robot_model_loader::RobotModelLoader::Options params(read(argv[1]),read(argv[2]));
    params.load_kinematics_solvers=false;
    robot_model_loader::RobotModelLoader loader(n,params);
    auto scene=std::make_shared<planning_scene::PlanningScene>(loader.getModel());
    using Adapter=planning_interface::PlanningRequestAdapter;
    pluginlib::ClassLoader<Adapter> plugins("moveit_core","planning_interface::PlanningRequestAdapter");
    auto adapter=plugins.createSharedInstance("rebot_pinocchio_kinematics/MeasuredStartBounds");
    adapter->initialize(n,"");
    auto pub=n->create_publisher<Frame>("~/fixture_only",10);
    Frame frame;
    for (const auto* arm: {"left","right"})
      for (int j=1;j<=6;++j) {
        frame.name.push_back(std::string(arm)+"_joint"+std::to_string(j));
        frame.position.push_back(j==2?.14:0.);
      }
    auto plan=[&](const std::string& side,double expected) {
      planning_interface::MotionPlanRequest req;
      req.group_name=side+"_arm"; req.start_state.is_diff=true;
      auto code=adapter->adapt(scene,req).val;
      if (code==Error::SUCCESS) {
        auto &q=req.start_state.joint_state;
        auto it=std::find(q.name.begin(),q.name.end(),side+"_joint2");
        check(it!=q.name.end() && q.position[it-q.name.begin()]==expected,"wrong retained target");
      }
      return code;
    };
    rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(),3);
    executor.add_node(n);
    auto worker=std::async(std::launch::async,[&] {executor.spin();});
    try {
      for (int i=0;i<100 && !pub->get_subscription_count();++i) std::this_thread::sleep_for(10ms);
      check(pub->get_subscription_count()==1,"expected one private test subscription");
      auto send=[&](Frame m,double age=0.) {
        m.header.stamp=n->now()-rclcpp::Duration::from_seconds(age);
        pub->publish(m);
      };
      auto post=[&](Frame m,double age=0.) {
        for(int i=0;i<4;++i) {send(m,age);std::this_thread::sleep_for(12ms);}
      };
      check(plan("left",.14)==Error::START_STATE_INVALID,"no HOLD accepted");
      int failed=0;
      for (int delay: {427,520}) {
        post(frame);
        check(plan("left",.14)==Error::SUCCESS,"healthy HOLD refused");
        std::promise<void> entered;
        std::promise<std::pair<int,int>> outcome;
        rclcpp::TimerBase::SharedPtr long_service;
        long_service=n->create_wall_timer(30ms,[&] {
          long_service->cancel();
          entered.set_value();
          std::this_thread::sleep_for(std::chrono::milliseconds(delay));
          try {
            int l=plan("left",.25),r=plan("right",.35);
            outcome.set_value({l,r});
          } catch(...) { outcome.set_exception(std::current_exception()); }
        });
        auto done=outcome.get_future();
        check(entered.get_future().wait_for(1s)==std::future_status::ready,"executor did not start");
        Frame current=frame;current.position[1]=.25;current.position[7]=.35;
        int count=0;
        do {send(current);++count;} while (done.wait_for(20ms)!=std::future_status::ready && count<80);
        check(done.wait_for(500ms)==std::future_status::ready,"timeout");
        auto answer=done.get();
        std::cout<<"delay_ms="<<delay<<" valid_frames="<<count<<" left="<<answer.first
                 <<" right="<<answer.second<<" (success=1)"<<std::endl;
        failed+=answer.first!=Error::SUCCESS;failed+=answer.second!=Error::SUCCESS;
      }
      post(frame);
      std::this_thread::sleep_for(160ms);
      check(plan("right",.14)==Error::START_STATE_INVALID,"missing stream accepted");
      for (auto which: {"old","future","duplicate","missing","nonfinite","bounds","length"}) {
        Frame bad=frame;std::string kind=which;
        if(kind=="duplicate")bad.name[0]=bad.name[2];
        if(kind=="missing")bad.name[0]="unknown";
        if(kind=="nonfinite")bad.position[0]=std::numeric_limits<double>::quiet_NaN();
        if(kind=="bounds")bad.position[0]=99.;
        if(kind=="length")bad.position.pop_back();
        post(bad,kind=="old"?.3:kind=="future"?-.3:0.);
        check(plan("left",.14)==Error::START_STATE_INVALID,"accepted "+kind+" target");
      }
      post(frame);
      check(plan("right",.14)==Error::SUCCESS,"recovery after rejected frame failed");
      check(failed==0,"fresh HOLD starved while default group busy");
      std::cout<<"PASS isolated HOLD freshness, integrity, bounds and recovery"<<std::endl;
    } catch(...) {executor.cancel();worker.wait();throw;}
    executor.cancel();worker.get();
  } catch (const std::exception& ex) {std::cerr<<ex.what()<<std::endl;result=1;}
  rclcpp::shutdown();
  return result;
}
