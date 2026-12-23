#pragma once
#include <chrono>
#include <cstddef>
#include <malloc.h>

namespace rebot_bt {
// Return allocator-owned free pages only. Live models, plans and caches keep
// their addresses and contents; this never unloads or reconstructs anything.
struct HeapReclaim {
  bool attempted = false;
  std::size_t free_bytes = 0;
  double milliseconds = 0.;
};
inline HeapReclaim reclaim_unused_heap() {
  HeapReclaim result;
#ifdef __GLIBC__
  result.free_bytes = mallinfo2().fordblks;
  if(result.free_bytes < 128u * 1024u * 1024u)return result;
  const auto start = std::chrono::steady_clock::now();
  result.attempted = true;
  malloc_trim(0);
  result.milliseconds = std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
#endif
  return result;
}

class IdleMemory {
public:
  using Clock = std::chrono::steady_clock;
  void activity(Clock::time_point now=Clock::now()) { pending_=true; last_=now; }
  template<class Reclaim>
  bool poll(bool idle, Clock::time_point now, Reclaim reclaim) {
    if(!idle) {activity(now);return false;}
    if(!pending_ || now-last_<std::chrono::seconds(10))return false;
    pending_=false;
    reclaim();
    return true;
  }
private:
  bool pending_=true;
  Clock::time_point last_=Clock::now();
};
}
