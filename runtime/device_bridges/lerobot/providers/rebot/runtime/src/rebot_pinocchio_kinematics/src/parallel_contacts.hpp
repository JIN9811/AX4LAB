#pragma once
#include "home_contact_policy.hpp"
#include <future>
#include <thread>
#include <vector>
#include <atomic>
#include <functional>
#include <condition_variable>
#include <deque>
#include <mutex>

namespace home_contact {
// Keep FCL's thread-local mesh caches across plans. Jobs receive fresh scene
// diffs and states on every invocation. No contact decisions are cached.
class ContactWorkers {
  std::mutex mutex_;
  std::condition_variable ready_;
  std::deque<std::packaged_task<void()>> work_;
  std::vector<std::thread> threads_;
  bool stopping_ = false;
  void loop() {
    for (;;) {
      std::packaged_task<void()> job;
      {
        std::unique_lock<std::mutex> lock(mutex_);
        ready_.wait(lock, [&]{return stopping_ || !work_.empty();});
        if (work_.empty()) return;
        job = std::move(work_.front());
        work_.pop_front();
      }
      job();
    }
  }
  void stop() {
    {std::lock_guard<std::mutex> lock(mutex_); stopping_ = true;}
    ready_.notify_all();
    for(auto& t : threads_) if(t.joinable()) t.join();
  }
public:
  ContactWorkers() {
    try {
      const auto count=std::clamp(std::thread::hardware_concurrency(),1u,20u);
      threads_.reserve(count);
      for(unsigned i=0;i<count;++i) threads_.emplace_back([this]{loop();});
    } catch(...) {stop();throw;}
  }
  ~ContactWorkers(){stop();}
  template<class F> std::future<void> submit(F&& fn) {
    std::packaged_task<void()> task(std::forward<F>(fn));
    auto result=task.get_future();
    {std::lock_guard<std::mutex> lock(mutex_);work_.push_back(std::move(task));}
    ready_.notify_one();
    return result;
  }
};

inline ContactWorkers& contactWorkers(){
  static ContactWorkers pool;
  return pool;
}

// Only independent geometry queries run concurrently. The caller retains the
// original sample order for bounds, clearance and contact-envelope decisions.
inline std::vector<Depths> sampleContacts(
    const planning_scene::PlanningSceneConstPtr& scene,
    const moveit::core::RobotState& initial,
    const std::vector<std::string>& names,
    const std::vector<std::vector<double>>& positions,
    size_t requested_workers=20,
    const std::function<bool(const Depths&)>& possible={}) {
  std::vector<Depths> results(positions.size());
  if(positions.empty())return results;
  for(const auto& point:positions)
    if(point.size()!=names.size())throw std::invalid_argument("Incomplete collision sample");
  const size_t workers=positions.size()<128?1:std::min<size_t>(
      {20,std::max<size_t>(1,requested_workers),std::max(1u,std::thread::hardware_concurrency())});
  std::atomic_size_t end_index{positions.size()};
  // Private diffs isolate lazy scene state; each worker owns its RobotState and
  // result slots. Immutable collision shapes remain shared, including tools.
  auto evaluate=[&](const planning_scene::PlanningSceneConstPtr& local,size_t first,size_t end) {
    auto state=initial;
    for(size_t i=first;i<end;++i) {
      if(i>=end_index.load())break;
      for(size_t j=0;j<names.size();++j)state.setVariablePosition(names[j],positions[i][j]);
      state.update();
      results[i]=depths(*local,state); // Full robot, not just the moving group.
      if(possible&&!possible(results[i])) {
        auto previous=end_index.load();
        while(i+1<previous&&!end_index.compare_exchange_weak(previous,i+1)){}
      }
    }
  };
  if(workers==1){evaluate(scene,0,positions.size());results.resize(end_index.load());return results;}
  std::vector<planning_scene::PlanningSceneConstPtr> scenes;
  for(size_t i=0;i<workers;++i)scenes.push_back(scene->diff());
  std::vector<std::future<void>> jobs;
  jobs.reserve(workers);
  // packaged_task futures do not implicitly join on destruction.
  struct Drain {
    std::vector<std::future<void>>& jobs;
    ~Drain(){for(auto& job:jobs)if(job.valid())job.wait();}
  } drain{jobs};
  for(size_t i=0;i<workers;++i) {
    auto local=scenes[i];
    const size_t first=positions.size()*i/workers,end=positions.size()*(i+1)/workers;
    jobs.push_back(contactWorkers().submit([&,local,first,end]{evaluate(local,first,end);}));
  }
  // Drain joins outstanding jobs even when submission or get() throws.
  for(auto& job:jobs)job.get();
  // Every earlier sample is complete, including the earliest definite reject.
  // The ordered caller must still fold that rejection; unchecked suffixes are
  // never returned as empty/clear contact results.
  results.resize(end_index.load());
  return results;
}
}
