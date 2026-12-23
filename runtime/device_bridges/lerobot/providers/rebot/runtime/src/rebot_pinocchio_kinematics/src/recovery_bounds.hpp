#pragma once
#include <cmath>
#include <algorithm>
namespace recovery_bounds {
// At most 0.00573 degrees: repair numeric drift, never expand allowed bounds.
inline bool correct(double previous,double next,double lo,double hi,double& result) {
  if(!std::isfinite(previous)||!std::isfinite(next)||!std::isfinite(lo)||!std::isfinite(hi)||lo>hi)return false;
  result=std::clamp(next,std::min(previous,lo),std::max(previous,hi));
  return std::abs(result-next)<=1e-4;
}
inline bool allowed(double previous,double next,double lo,double hi) {
  if(!std::isfinite(previous)||!std::isfinite(next))return false;
  if(previous<lo)return next>=previous-1e-9 && next<=hi;
  if(previous>hi)return next<=previous+1e-9 && next>=lo;
  return next>=lo && next<=hi;
}
}
