#pragma once
#include <exception>
#include <stdexcept>
namespace rebot_bt {
// Acceptance transfers motion responsibility to the native server. An exception
// in result transport is not evidence that the accepted motion has terminated.
template<class Work,class Cancel,class Unresolved>
void guard_accepted_action(Work work,Cancel cancel,Unresolved unresolved) {
  bool terminal=false;
  try {work(terminal);}
  catch(...) {
    const auto original=std::current_exception();
    if(!terminal) {
      try{cancel();}catch(...){}
      unresolved();
      throw std::runtime_error("UNKNOWN: native result unavailable; cancellation requested and replacement blocked");
    }
    std::rethrow_exception(original);
  }
}
}
