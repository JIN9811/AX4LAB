#pragma once
#include "rebot_bt_console/validation.hpp"
#include <behaviortree_cpp/action_node.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <poll.h>
#include <functional>
#include <cerrno>
#include <cstring>

namespace rebot_bt {
// A connection belongs to exactly one activation (including Repeat / Retry).
// Closing its write end cancels that activation, never another user's rollout.
class VlaLeaf final : public BT::StatefulActionNode {
  using Json=nlohmann::json;
  using Report=std::function<void(const std::string&,const std::string&,const std::string&)>;
  std::function<bool()> paused_;
  std::function<std::string()> run_;
  Report report_;
  bool simulation_;
  int fd_=-1;
  void clear() {if(fd_>=0){::close(fd_);fd_=-1;}}
  BT::NodeStatus fail(const std::string& message) {
    clear(); report_(name(),"FAILURE",message); return BT::NodeStatus::FAILURE;
  }
public:
  VlaLeaf(const std::string& name,const BT::NodeConfig& config,std::function<bool()> paused,
          std::function<std::string()> run,Report report,bool simulation)
    :StatefulActionNode(name,config),paused_(std::move(paused)),run_(std::move(run)),
     report_(std::move(report)),simulation_(simulation){}
  ~VlaLeaf() override {clear();}
  static BT::PortsList providedPorts(){return {BT::InputPort<std::string>("vla_spec")};}
  BT::NodeStatus executeTick() override {
    if(status()==BT::NodeStatus::IDLE && paused_())return BT::NodeStatus::RUNNING;
    return StatefulActionNode::executeTick();
  }
  BT::NodeStatus onStart() override {
    auto params=vla_spec(getInput<std::string>("vla_spec").value());
    if(simulation_) {
      report_(name(),"SUCCESS","VLA workflow simulation only; no inference");
      return BT::NodeStatus::SUCCESS;
    }
    sockaddr_un addr{}; addr.sun_family=AF_UNIX;
    std::strcpy(addr.sun_path,"/data/vla.sock");
    fd_=::socket(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
    if(fd_<0 || ::connect(fd_,reinterpret_cast<sockaddr*>(&addr),sizeof(addr))<0)
      return fail("VLA worker is not connected");
    const auto packet=Json{{"command","execute"},{"run_id",run_()},{"node_id",name()},{"params",params}}.dump();
    if(::send(fd_,packet.data(),packet.size(),MSG_NOSIGNAL)!=ssize_t(packet.size()))
      return fail("Could not dispatch VLA node");
    return BT::NodeStatus::RUNNING;
  }
  BT::NodeStatus onRunning() override {
    char buf[32768];
    const auto n=::recv(fd_,buf,sizeof(buf),MSG_DONTWAIT);
    if(n<0 && (errno==EINTR || errno==EAGAIN))return BT::NodeStatus::RUNNING;
    if(n<=0)return fail("VLA connection lost before completion");
    try {
      auto result=Json::parse(buf,buf+n);
      if(result.at("state")=="playing") {
        report_(name(),"RUNNING",result.dump());
        return BT::NodeStatus::RUNNING;
      }
      clear();
      if(result.at("state")!="done")return fail(result.value("message","VLA execution failed"));
      report_(name(),"SUCCESS",result.at("message").get<std::string>());
      return BT::NodeStatus::SUCCESS;
    } catch(const std::exception&) {return fail("Invalid VLA reply");}
  }
  void onHalted() override {
    if(fd_<0)return;
    ::shutdown(fd_,SHUT_WR);
    pollfd f{fd_,POLLIN,0};
    // Wait for teardown, including a pending 'playing' notification.
    for(int i=0;i<2;++i) {
      if(::poll(&f,1,5000)<=0) {report_(name(),"FAILURE","VLA cancellation not confirmed");break;}
      if(onRunning()!=BT::NodeStatus::RUNNING)break;
    }
    clear();
  }
};
}
