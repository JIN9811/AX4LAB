#include "rebot_bt_console/pick_worker_request.hpp"
#include <stdexcept>
#include <iostream>

int main() {
  using Json = nlohmann::json;
  int plans = 0;
  auto plan = [&](const std::filesystem::path& directory) {
    if (directory != "/data/graspnet-mtc-test") throw std::runtime_error("wrong plan directory");
    ++plans;
  };
  rebot_bt::dispatch_pick_worker_request(Json{{"warm", true}}, plan);
  if (plans != 0) throw std::runtime_error("warm request entered planning");
  rebot_bt::dispatch_pick_worker_request(Json{{"directory", "/data/graspnet-mtc-test"}}, plan);
  if (plans != 1) throw std::runtime_error("normal request did not plan exactly once");
  for (const auto& invalid : {Json{{"warm", false}}, Json{{"warm", "true"}},
       Json{{"warm", true}, {"directory", "/data/graspnet-mtc-test"}},
       Json{{"directory", "/data/other"}}, Json{{"directory", "/tmp/graspnet-mtc-test"}}}) {
    bool rejected = false;
    try { rebot_bt::dispatch_pick_worker_request(invalid, plan); }
    catch (const std::exception&) { rejected = true; }
    if (!rejected || plans != 1) throw std::runtime_error("invalid request entered planning");
  }
  std::cout << "warm dispatch and normal request checks passed\n";
}
