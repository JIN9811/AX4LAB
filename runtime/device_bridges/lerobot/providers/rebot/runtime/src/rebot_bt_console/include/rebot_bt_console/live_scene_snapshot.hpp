#pragma once
#include <moveit_msgs/msg/planning_scene.hpp>
#include <moveit_msgs/srv/get_planning_scene.hpp>
#include <rclcpp/rclcpp.hpp>
#include <rclcpp/serialization.hpp>
#include <nlohmann/json.hpp>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <set>
#include <tuple>
#include <unistd.h>

namespace rebot_bt {
template<class Message>
void snapshot_write_cdr(const std::filesystem::path& path, const Message& msg) {
  rclcpp::Serialization<Message> codec;
  rclcpp::SerializedMessage serialized;
  codec.serialize_message(&msg, &serialized);
  const auto& bytes = serialized.get_rcl_serialized_message();
  std::ofstream stream(path, std::ios::binary);
  stream.write(reinterpret_cast<const char*>(bytes.buffer), bytes.buffer_length);
  if (!stream) throw std::runtime_error("Cannot write scene snapshot");
}

// This is transport interning, not a planning-scene freshness cache. Every
// request obtains all current fields from MoveIt, even when layout IDs agree.
class SceneMeshPackets {
  using Json = nlohmann::json;
  using Mesh = shape_msgs::msg::Mesh;
  struct Entry { uint64_t id; Mesh mesh; };
  std::vector<Entry> previous_;
  uint64_t next_ = 1;
  const std::string epoch_ = std::to_string(::getpid()) + "-" + std::to_string(
      std::chrono::steady_clock::now().time_since_epoch().count());
public:
  const std::string& epoch() const { return epoch_; }
  size_t size() const { return previous_.size(); }
  void write(moveit_msgs::msg::PlanningScene scene, const std::filesystem::path& dir,
             const Json& known) {
    const bool same_epoch = known.value("epoch", "") == epoch_;
    const auto ids = known.value("known_meshes", std::vector<uint64_t>{});
    const std::set<uint64_t> available(same_epoch ? ids.begin() : ids.end(), ids.end());
    std::vector<Entry> current;
    Json refs = Json::array();
    auto intern = [&](Mesh& mesh, const std::string& scope, size_t object, size_t index) {
      uint64_t id = 0;
      for (const auto& entry : current) if (entry.mesh == mesh) { id = entry.id; break; }
      if (!id) {
        for (const auto& entry : previous_) if (entry.mesh == mesh) { id = entry.id; break; }
        if (!id) id = next_++;
        if (!available.count(id)) snapshot_write_cdr(dir / ("mesh-"+std::to_string(id)+".cdr"), mesh);
        current.push_back({id, std::move(mesh)});
      }
      mesh = Mesh{};
      refs.push_back({{"id",id},{"scope",scope},{"object",object},{"mesh",index}});
    };
    for (size_t i=0;i<scene.world.collision_objects.size();++i) {
      auto& meshes=scene.world.collision_objects[i].meshes;
      for (size_t j=0;j<meshes.size();++j) intern(meshes[j],"world",i,j);
    }
    for (size_t i=0;i<scene.robot_state.attached_collision_objects.size();++i) {
      auto& meshes=scene.robot_state.attached_collision_objects[i].object.meshes;
      for (size_t j=0;j<meshes.size();++j) intern(meshes[j],"attached",i,j);
    }
    snapshot_write_cdr(dir/"scene.cdr",scene);
    std::ofstream output(dir/"snapshot.json");
    output << Json{{"epoch",epoch_},{"meshes",refs}};
    if (!output) throw std::runtime_error("Cannot write scene mesh index");
    // Removed meshes are freed. There is never an accumulating scene history.
    previous_ = std::move(current);
  }
};

class LiveSceneSnapshot {
  rclcpp::Client<moveit_msgs::srv::GetPlanningScene>::SharedPtr client_;
  SceneMeshPackets packets_;
public:
  explicit LiveSceneSnapshot(const rclcpp::Node::SharedPtr& node)
    : client_(node->create_client<moveit_msgs::srv::GetPlanningScene>("/get_planning_scene")) {}
  void write(const std::filesystem::path& dir) {
    using namespace std::chrono_literals;
    if (!client_->wait_for_service(2s)) throw std::runtime_error("Current planning scene unavailable");
    nlohmann::json known;
    std::ifstream input(dir/"snapshot-request.json"); input >> known;
    auto request=std::make_shared<moveit_msgs::srv::GetPlanningScene::Request>();
    request->components.components=1023;
    auto response=client_->async_send_request(request);
    if (response.wait_for(10s)!=std::future_status::ready) {
      client_->remove_pending_request(response);
      throw std::runtime_error("Current planning scene timed out");
    }
    packets_.write(std::move(response.get()->scene),dir,known);
  }
};
}
