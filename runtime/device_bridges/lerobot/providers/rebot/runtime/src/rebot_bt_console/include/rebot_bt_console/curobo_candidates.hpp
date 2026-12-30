#pragma once
#include "rebot_bt_console/curobo_batch.hpp"
#include "rebot_bt_console/grasp_candidate.hpp"
#include <condition_variable>
#include <deque>
#include <fstream>
#include <future>
#include <optional>

namespace rebot_bt {

// A private queue per scene. Only geometric proposals cross the CUDA boundary.
// The owning MTC task still validates the entire motion and chooses the winner.
class CuroboCandidates {
  using Json=nlohmann::json;
  using Vector=std::vector<double>;
  using Clock=std::chrono::steady_clock;
  static constexpr size_t batch=4;
public:
  struct Job {
    size_t index;
    Vector start;
    Eigen::Isometry3d goal=Eigen::Isometry3d::Identity();
    std::vector<Vector> path;
    bool attempted=false;
    bool accepted=false;
    bool matches(const moveit::core::RobotState& state,const moveit::core::JointModelGroup* group) const {
      if(path.empty() || !group || group->getVariableCount()!=6)return false;
      Vector current;
      state.copyJointGroupPositions(group,current);
      return current==start;
    }
    // IK refinement and the exact MTC target are authoritative. Only connect
    // a nearby solution on the same joint branch. The added edge is checked
    // with every other edge by the normal MoveIt adapters.
    bool trajectory(const moveit::core::RobotState& source,const moveit::core::RobotState& target,
                    const moveit::core::JointModelGroup* group,trajectory_msgs::msg::JointTrajectory& out) const {
      if(!matches(source,group))return false;
      Vector end;
      target.copyJointGroupPositions(group,end);
      for(size_t j=0;j<end.size();++j)
        if(std::abs(path.back()[j]-end[j])>.04)return false;
      out.joint_names=group->getVariableNames();
      for(const auto& q:path)out.points.emplace_back().positions=q;
      out.points.back().positions=end;
      return true;
    }
  };

  CuroboCandidates(const Json& choices,const std::string& side,bool weighing,
                   const planning_scene::PlanningScenePtr& scene,const std::atomic_bool& done,
                   bool table_regrasp=false)
      : done_(done),jobs_(choices.size()),began_(Clock::now()) {
    for(size_t i=0;i<jobs_.size();++i)jobs_[i].index=i;
    try {
      const auto* dir=std::getenv("REBOT_CUROBO_DIR");
      if(!dir)return;
      Json status=Json::parse(std::ifstream(std::string(dir)+"/gpu.json"),nullptr,false);
      if(!status.contains("pose_queue") || status.value("batch",0)!=batch)return;
      const auto& arms=status.at("pose_queue");
      if(!arms.is_array() || std::find(arms.begin(),arms.end(),side)==arms.end())return;
      auto start=scene->getCurrentState();
      const auto* group=scene->getRobotModel()->getJointModelGroup(side+"_arm");
      if(!group || group->getVariableCount()!=6)return;
      // In weighing graphs the first distinct destination starts at HOME.
      // Never use that proposal if an authored graph reaches it differently.
      if(weighing && !start.setToDefaultValues(group,"home"))return;
      const auto* target=weighing ? (table_regrasp ? "table_carry" : "carry") : "pregrasp";
      for(auto& job:jobs_) {
        const auto& candidate=choices.at(job.index);
        const auto pose=grasp_pose(candidate.at(target)).pose;
        job.goal.translation()=Eigen::Vector3d(pose.position.x,pose.position.y,pose.position.z);
        const auto& q=pose.orientation;
        job.goal.linear()=Eigen::Quaterniond(q.w,q.x,q.y,q.z).normalized().toRotationMatrix();
        start.copyJointGroupPositions(group,job.start);
      }
      Json packet={{"side",side},{"names",group->getVariableNames()},{"boxes",CuroboBatch::boxes(*scene)}};
      if(packet.at("boxes").size()>64)return;
      worker_=std::async(std::launch::async,&CuroboCandidates::produce,this,
                         std::string(dir)+"/gpu.sock",std::move(packet));
    } catch(const std::exception&) {
      // Missing, older or cold GPU service. Use the original planner for every row.
    }
  }
  ~CuroboCandidates() { stop(); }
  void requestStop() {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      stopped_=true;
    }
    changed_.notify_all();
  }
  void stop() {
    requestStop();
    if(worker_.valid())worker_.wait();
  }
  Job* next() {
    std::unique_lock<std::mutex> lock(mutex_);
    if(!worker_.valid())return !done_ && cursor_<jobs_.size() ? &jobs_[cursor_++] : nullptr;
    // Favor returned paths over speculative CPU fallback. After two batches
    // of misses start retrying immediately, even if the GPU is still busy.
    changed_.wait(lock,[&]{return stopped_ || done_ || !ready_.empty() ||
                                  misses_.size()>=2*batch || finished_;});
    if(stopped_ || done_)return nullptr;
    auto& list=ready_.empty()?misses_:ready_;
    if(list.empty())return nullptr;
    const auto index=list.front();
    list.pop_front();
    changed_.notify_all();
    return &jobs_[index];
  }
  Json metrics() const {
    size_t accepted=0;
    for(const auto& job:jobs_)accepted+=job.accepted;
    return {{"queued",worker_.valid()?jobs_.size():0},{"batches",batches_},{"submitted",submitted_},
            {"returned",valid_},{"accepted",accepted},{"first_batch_s",first_},
            {"unavailable",unavailable_}};
  }
private:
  void produce(std::string socket,Json packet) {
    size_t first=0;
    try {
      while(first<jobs_.size()) {
        {
          std::unique_lock<std::mutex> lock(mutex_);
          // One batch of look-ahead avoids spending the entire GPU budget
          // on a request about to finish. The queue itself has no search cap.
          changed_.wait(lock,[&]{return stopped_ || done_ ||
                                      (ready_.size()<batch && misses_.size()<2*batch);});
          if(stopped_ || done_)break;
        }
        const size_t end=std::min(first+batch,jobs_.size());
        const auto begin=first;
        auto& poses=packet["poses"]=Json::array();
        auto& starts=packet["starts"]=Json::array();
        for(size_t i=first;i<end;++i) {
          const auto& job=jobs_[i];
          const auto& p=job.goal.translation();
          Eigen::Quaterniond q(job.goal.linear());
          poses.push_back({p.x(),p.y(),p.z(),q.x(),q.y(),q.z(),q.w()});
          starts.push_back(job.start);
        }
        ++batches_;
        submitted_+=end-first;
        const auto response=CuroboBatch::exchange(socket,packet,&done_);
        if(done_)break;
        if(!response.is_array() || response.size()!=end-first) {
          unavailable_=true;
          break;
        }
        if(first==0)first_=std::chrono::duration<double>(Clock::now()-began_).count();
        {
          std::lock_guard<std::mutex> lock(mutex_);
          for(;first<end;++first) {
            auto& job=jobs_[first];
            const auto& path=response.at(first-begin);
            job.attempted=true;
            if(path.is_array() && path.size()>=2 && path.size()<=4096) {
              auto points=path.get<std::vector<Vector>>();
              bool valid=std::all_of(points.begin(),points.end(),[](const auto& point){
                return point.size()==6 && std::all_of(point.begin(),point.end(),[](double q){return std::isfinite(q);});
              });
              if(valid)for(size_t j=0;j<6;++j)valid &= std::abs(points.front()[j]-job.start[j])<=1e-6;
              if(valid)job.path=std::move(points);
            }
            if(!job.path.empty())++valid_;
            (job.path.empty()?misses_:ready_).push_back(first);
          }
        }
        changed_.notify_all();
      }
    } catch(const std::exception&) { unavailable_=true; }
    {
      std::lock_guard<std::mutex> lock(mutex_);
      // A missing or malformed reply must never drop a candidate.
      if(!stopped_ && !done_)for(;first<jobs_.size();++first)misses_.push_back(first);
      finished_=true;
    }
    changed_.notify_all();
  }
  const std::atomic_bool& done_;
  std::vector<Job> jobs_;
  Clock::time_point began_;
  std::mutex mutex_;
  std::condition_variable changed_;
  std::deque<size_t> ready_,misses_;
  std::future<void> worker_;
  size_t cursor_=0,batches_=0,submitted_=0,valid_=0;
  bool finished_=false,stopped_=false,unavailable_=false;
  double first_=0.;
};
}  // namespace rebot_bt
