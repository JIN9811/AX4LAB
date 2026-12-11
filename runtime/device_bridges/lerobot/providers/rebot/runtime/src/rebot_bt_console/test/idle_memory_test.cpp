#include "rebot_bt_console/idle_memory.hpp"
#include <cassert>
#include <cstring>
#include <fstream>
#include <iostream>
#include <vector>
#include <unistd.h>

std::size_t rss() {
  std::ifstream file("/proc/self/statm");std::size_t total=0,resident=0;
  file>>total>>resident;return resident*sysconf(_SC_PAGESIZE);
}
int main() {
  using namespace std::chrono_literals;
  rebot_bt::IdleMemory policy;
  const auto start=rebot_bt::IdleMemory::Clock::now();policy.activity(start);
  int calls=0;auto reclaim=[&]{++calls;};
  assert(!policy.poll(false,start+20s,reclaim));
  assert(!policy.poll(true,start+29s,reclaim));
  assert(policy.poll(true,start+30s,reclaim));assert(calls==1);
  assert(!policy.poll(true,start+60s,reclaim));
  policy.activity(start+61s);
  assert(!policy.poll(true,start+70s,reclaim));
  assert(policy.poll(true,start+71s,reclaim));assert(calls==2);
#ifdef __GLIBC__
  // Create allocator retention with live blocks between freed large buffers.
  // Disable automatic trimming only in this isolated test process.
  mallopt(M_MMAP_THRESHOLD,1024*1024*1024);mallopt(M_TRIM_THRESHOLD,-1);
  std::vector<void*> temporary,live;
  for(int i=0;i<256;++i) {
    auto p=malloc(1024*1024);assert(p);memset(p,0x55,1024*1024);temporary.push_back(p);
    auto keep=malloc(4096);assert(keep);memset(keep,0x37,4096);live.push_back(keep);
  }
  for(auto p:temporary)free(p);
  const auto before=rss();const auto result=rebot_bt::reclaim_unused_heap();const auto after=rss();
  assert(result.attempted);assert(before>after+128u*1024u*1024u);
  for(auto p:live) {for(int i=0;i<4096;++i)assert(static_cast<unsigned char*>(p)[i]==0x37);free(p);}
  std::cout<<"retained MiB="<<before/1048576.<<" reclaimed MiB="<<(before-after)/1048576.
           <<" time_ms="<<result.milliseconds<<'\n';
#endif
}
