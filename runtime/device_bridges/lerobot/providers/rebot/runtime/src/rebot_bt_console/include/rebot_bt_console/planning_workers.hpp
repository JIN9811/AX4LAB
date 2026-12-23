#pragma once
#include <algorithm>
#include <boost/asio/post.hpp>
#include <boost/asio/thread_pool.hpp>
#include <future>
#include <thread>

namespace rebot_bt {
// Keep thread-local MoveIt/FCL caches alive. No mutable RobotState, scene
// or collision result survives a job. Only a planner thread waits for jobs.
class PlanningWorkers {
  boost::asio::thread_pool pool_{std::clamp(std::thread::hardware_concurrency() * 3 / 5, 1u, 12u)};
public:
  template<class F> auto submit(F&& fn) {
    std::packaged_task<std::invoke_result_t<F>()> job(std::forward<F>(fn));
    auto result=job.get_future();
    boost::asio::post(pool_,std::move(job));
    return result;
  }
};
inline PlanningWorkers& planning_workers() {
  static PlanningWorkers workers;
  return workers;
}
}  // namespace rebot_bt
