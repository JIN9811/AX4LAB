#pragma once
#include <filesystem>
#include <nlohmann/json.hpp>
#include <stdexcept>
#include <string>

namespace rebot_bt {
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
