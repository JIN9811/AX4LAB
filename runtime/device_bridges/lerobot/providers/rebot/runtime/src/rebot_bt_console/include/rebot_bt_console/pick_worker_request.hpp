#pragma once
#include <atomic>
#include <filesystem>
#include <nlohmann/json.hpp>
#include <optional>
#include <stdexcept>
#include <string>

namespace rebot_bt {
// The worker's robot model is immutable. Its validation belongs to one
// move_group instance and is invalidated by relevant parameter events.
template<class Identity>
class PickConfigurationCache {
  std::optional<Identity> verified_;
public:
  template<class Check>
  bool matches(const std::optional<Identity>& source, const std::atomic_bool& changed, Check check) {
    if (changed.load()) return false;
    if (!source || source != verified_) {
      verified_.reset();
      if (!check()) return false;
      verified_ = source;
    }
    return !changed.load();
  }
};

template<class Plan>
void dispatch_pick_worker_request(const nlohmann::json& request, Plan&& plan) {
  if (request.contains("warm")) {
    if (request.size() == 1 && request.at("warm").is_boolean() && request.at("warm").get<bool>())
      return;
    throw std::runtime_error("Expected a standalone warm readiness request");
  }
  const auto directory = std::filesystem::path(request.at("directory").get<std::string>());
  if (directory.parent_path() != "/data" || directory.filename().string().rfind("graspnet-mtc-", 0) != 0)
    throw std::runtime_error("Expected a private pick planning directory");
  plan(directory);
}
}
