#pragma once

#include "rebot_bt_console/pick_worker_request.hpp"
#include <atomic>
#include <chrono>
#include <fstream>
#include <thread>

namespace rebot_bt {
// Keep a pickup's native lane until the host has built the exact attachment,
// solved the authored continuation and prepared both release scenes. The
// private request directory is already shared across the container boundary.
template<class Solve>
void complete_pick(const std::filesystem::path& output, const std::atomic_bool& stop, Solve&& solve) {
  using Json = nlohmann::json;
  using Clock = std::chrono::steady_clock;
  namespace fs = std::filesystem;
  const auto write = [&](const fs::path& path, const Json& value) {
    const auto temp = path.string() + ".tmp";
    std::ofstream stream(temp);
    stream.exceptions(std::ios::badbit | std::ios::failbit);
    stream << value;
    stream.close();
    fs::rename(temp, path);
  };
  write(output/"pickup.ready", true);
  for (size_t n = 0; !stop; ++n) {
    const auto key = std::to_string(n);
    const auto file = output/("request-" + key);
    // Bound an orphaned handoff only. Native planning has its own timeouts.
    const auto deadline = Clock::now() + std::chrono::seconds(60);
    while (!fs::exists(file)) {
      if (stop) return;
      if (Clock::now() > deadline) throw std::runtime_error("Connected planner host unavailable");
      std::this_thread::sleep_for(std::chrono::milliseconds(3));
    }
    const auto request = Json::parse(std::ifstream(file));
    if (request.contains("accepted")) {
      if (n && request.at("accepted") == true) return;
      throw std::runtime_error(request.value("error", "Incomplete scale route"));
    }
    Json reply;
    try {
      if (!request.contains("directory")) throw std::runtime_error("Missing continuation directory");
      dispatch_pick_worker_request(request, [&](const fs::path& dir) { solve(output / dir.filename()); });
      reply = {{"ok", true}};
    } catch (const std::exception& error) {
      reply = {{"ok", false}, {"error", error.what()}};
    }
    if (!stop) write(output/("reply-" + key), reply);
  }
}
}  // namespace rebot_bt
