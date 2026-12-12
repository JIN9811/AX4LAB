#pragma once
#include "home_contact_policy.hpp"
#include <future>
#include <thread>
#include <vector>
#include <atomic>
#include <functional>

namespace home_contact {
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
  for(size_t i=0;i<workers;++i) {
    auto local=scenes[i];
    const size_t first=positions.size()*i/workers,end=positions.size()*(i+1)/workers;
    jobs.push_back(std::async(std::launch::async,[&,local,first,end]{evaluate(local,first,end);}));
  }
  // Future destruction joins outstanding jobs even when one get() throws.
  for(auto& job:jobs)job.get();
  // Every earlier sample is complete, including the earliest definite reject.
  // The ordered caller must still fold that rejection; unchecked suffixes are
  // never returned as empty/clear contact results.
  results.resize(end_index.load());
  return results;
}
}
