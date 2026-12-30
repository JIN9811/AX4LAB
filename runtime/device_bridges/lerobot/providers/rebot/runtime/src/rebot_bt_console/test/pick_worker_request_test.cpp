#include "rebot_bt_console/pick_worker_request.hpp"
#include <stdexcept>
#include <iostream>

int main() {
  rebot_bt::PickConfigurationCache<int> config;
  std::atomic_bool changed{false};
  int reads = 0;
  auto read = [&] { ++reads; return true; };
  for (int i = 0; i < 100; ++i)
    if (!config.matches(1, changed, read)) throw std::runtime_error("unchanged planner lost readiness");
  if (reads != 1) throw std::runtime_error("repeated configuration read during a transfer");
  if (!config.matches(2, changed, read) || reads != 2) throw std::runtime_error("missed move_group restart");
  if (config.matches(3, changed, [] { return false; })) throw std::runtime_error("accepted mismatched configuration");
  if (!config.matches(3, changed, read) || reads != 3) throw std::runtime_error("cached failed check");
  config.matches(std::nullopt, changed, read);
  config.matches(std::nullopt, changed, read);
  if (reads != 5) throw std::runtime_error("cached unidentified parameter publisher");
  if (config.matches(4, changed, [&] { changed = true; return true; }) ||
      config.matches(4, changed, read)) throw std::runtime_error("ignored parameter change");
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
