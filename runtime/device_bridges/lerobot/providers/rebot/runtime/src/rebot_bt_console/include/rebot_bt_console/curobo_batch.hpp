#pragma once
#include <moveit/planning_pipeline/planning_pipeline.hpp>
#include <moveit/kinematic_constraints/utils.hpp>
#include <moveit/robot_state/conversions.hpp>
#include <moveit/robot_trajectory/robot_trajectory.hpp>
#include <nlohmann/json.hpp>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <atomic>
#include <chrono>
#include <cstring>
#include <cstdlib>
#include <mutex>

namespace rebot_bt {
// One cache per MTC request. Only untrusted proposals are shared. Acceptance
// always runs through MoveIt's adapters on the incoming stage's exact scene.
class CuroboBatch {
  friend class CuroboCandidates;
  using Json=nlohmann::json;
  using Vector=std::vector<double>;
  using Pair=std::pair<Vector,Vector>;
  using Clock=std::chrono::steady_clock;
  std::map<Pair,Json> predictions_;
  std::vector<Pair> upcoming_;
  size_t packets_=0, submitted_=0, reused_=0, peak_=0;
  std::mutex mutex_;
  bool unavailable_=false;

  static Json boxes(const planning_scene::PlanningScene& scene) {
    Json out=Json::array();
    auto add=[&](const shapes::ShapeConstPtr& shape,const Eigen::Isometry3d& t){
      if(shape->type!=shapes::BOX) return;
      const auto* b=static_cast<const shapes::Box*>(shape.get());
      Eigen::Quaterniond q(t.linear());
      const auto& p=t.translation();
      out.push_back({b->size[0],b->size[1],b->size[2],p.x(),p.y(),p.z(),q.w(),q.x(),q.y(),q.z()});
    };
    for(const auto& id:scene.getWorld()->getObjectIds()){
      const auto& object=scene.getWorld()->getObject(id);
      for(size_t i=0;i<object->shapes_.size();++i)
        add(object->shapes_[i],object->global_shape_poses_[i]);
    }
    const auto& state=scene.getCurrentState();
    for(auto* link:scene.getRobotModel()->getLinkModelsWithCollisionGeometry()){
      const auto& name=link->getName();
      if(name.rfind("left_",0)==0||name.rfind("right_",0)==0) continue;
      for(size_t i=0;i<link->getShapes().size();++i)
        add(link->getShapes()[i],state.getCollisionBodyTransform(link,i));
    }
    return out;
  }

  static Json exchange(const std::string& path,const Json& data,const std::atomic_bool* done=nullptr) {
    sockaddr_un addr{};addr.sun_family=AF_UNIX;
    if(path.size()>=sizeof(addr.sun_path))return {};
    std::memcpy(addr.sun_path,path.c_str(),path.size()+1);
    struct Socket{int fd;~Socket(){if(fd>=0)::close(fd);}} sock{::socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0)};
    if(sock.fd<0 || ::connect(sock.fd,reinterpret_cast<sockaddr*>(&addr),sizeof(addr)))return {};
    auto text=data.dump()+"\n";
    if(text.size()>65535 || ::send(sock.fd,text.data(),text.size(),MSG_NOSIGNAL)!=ssize_t(text.size()))return {};
    auto end=Clock::now()+std::chrono::milliseconds(done?300:180);
    std::string reply;
    while(reply.size()<1024*1024){
      auto ms=std::chrono::duration_cast<std::chrono::milliseconds>(end-Clock::now()).count();
      pollfd pfd{sock.fd,POLLIN,0};
      if(ms<=0 || (done && done->load()))return {};
      const int ready=::poll(&pfd,1,done?std::min(10,int(ms)):int(ms));
      if(ready<0)return {};
      if(!ready)continue;
      char chunk[16384];auto n=::recv(sock.fd,chunk,sizeof(chunk),0);
      if(n<0)return {};
      if(n==0)return Json::parse(reply,nullptr,false);
      reply.append(chunk,n);
    }
    return {};
  }
public:
  // Only queue true start/goal pairs. A future stage with even a single
  // changed joint is recomputed and always goes through its own scene checks.
  void enqueue(const Vector& start,const Vector& goal) {
    if(start.size()!=6 || goal.size()!=6 || start==goal)return;
    Pair item{start,goal};
    if(!predictions_.count(item) && std::find(upcoming_.begin(),upcoming_.end(),item)==upcoming_.end())
      upcoming_.push_back(std::move(item));
  }
  Json metrics() const {
    return {{"batches",packets_},{"paths",submitted_},{"peak_batch",peak_},{"reused",reused_}};
  }
  bool propose(const planning_scene::PlanningSceneConstPtr& from,const planning_scene::PlanningSceneConstPtr& to,
               const moveit::core::JointModelGroup* group,trajectory_msgs::msg::JointTrajectory& out) {
    const auto* dir=std::getenv("REBOT_CUROBO_DIR");
    if(!dir || !group || (group->getName()!="left_arm"&&group->getName()!="right_arm"))return false;
    std::lock_guard<std::mutex> guard(mutex_);
    if(unavailable_ || ::access((std::string(dir)+"/gpu.json").c_str(),R_OK))return false;
    Vector a,b;
    from->getCurrentState().copyJointGroupPositions(group,a);
    to->getCurrentState().copyJointGroupPositions(group,b);
    if(a.size()!=6 || b.size()!=6 || a==b)return false;
    Pair query{a,b};
    auto found=predictions_.find(query);
    if(found==predictions_.end()){
      std::vector<Pair> pairs{query};
      auto append=[&](const Vector& begin,const Vector& end){
        Pair p{begin,end};
        if(pairs.size()<4 && begin!=end && !predictions_.count(p) &&
           std::find(pairs.begin(),pairs.end(),p)==pairs.end())pairs.push_back(p);
      };
      for(const auto& pair:upcoming_)append(pair.first,pair.second);
      upcoming_.clear();
      Json packet={{"side",group->getName()=="left_arm"?"left":"right"},{"names",group->getVariableNames()},
                   {"boxes",boxes(*from)},{"pairs",pairs}};
      auto response=exchange(std::string(dir)+"/gpu.sock",packet);
      if(!response.is_array()||response.size()!=pairs.size()){unavailable_=true;return false;}
      ++packets_;
      submitted_+=pairs.size();
      peak_=std::max(peak_,pairs.size());
      for(size_t i=0;i<pairs.size();++i)
        if(response[i].is_array()&&!response[i].empty())predictions_.emplace(pairs[i],std::move(response[i]));
      found=predictions_.find(query);
    }else ++reused_;
    if(found==predictions_.end())return false;
    out.joint_names=group->getVariableNames();
    for(const auto& q:found->second){
      auto& point=out.points.emplace_back();point.positions=q.get<Vector>();
    }
    return true;
  }
};
}  // namespace rebot_bt
