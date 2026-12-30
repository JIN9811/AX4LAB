#include "rebot_bt_console/table_regrasp.hpp"
#include <limits>

using Json = nlohmann::json;

template<class F> void expect_rejection(F check) {
  try { check(); }
  catch (const std::invalid_argument&) { return; }
  throw std::runtime_error("Expected invalid table regrasp to be rejected");
}

int main() {
  Json config{{"axis", "x"}, {"point_xy_m", {.24, -.13}}, {"print_yaw_deg", 0}};
  rebot_bt::validate_table_regrasp(config);
  config["axis"] = "y";
  rebot_bt::validate_table_regrasp(config);
  config["axis"] = "z";
  expect_rejection([&] { rebot_bt::validate_table_regrasp(config); });
  config["axis"] = "y";
  config["point_xy_m"][0] = std::numeric_limits<double>::infinity();
  expect_rejection([&] { rebot_bt::validate_table_regrasp(config); });

  auto stages = Json::array();
  auto add = [&](std::string key, std::string solver = {}) {
    Json stage{{"name", "Edited label"}, {"id", "step_" + std::to_string(stages.size())}};
    if (solver.empty()) stage["action"] = key;
    else {
      stage["target"] = key;
      stage["solver"] = solver;
    }
    stages.push_back(stage);
  };
  add("restore_scale_collision");
  add("base_transit", "cartesian");
  add("home_transit", "ompl");
  add("table_carry", "seeded_ompl");
  add("table_place", "cartesian");
  add("table_open", "joint");
  add("table_detach");
  add("table_retreat", "cartesian");
  add("table_pregrasp", "seeded_ompl");
  add("table_allow_contact");
  add("table_grasp", "cartesian");
  add("table_close", "joint");
  add("table_attach");
  add("table_lift", "cartesian");
  add("restore_table_collision");
  add("carry", "seeded_ompl");
  rebot_bt::require(rebot_bt::validate_table_regrasp_stages(stages) == 3, "Wrong transit boundary");
  const auto transit = Json{{"id","table-pass"},{"name","Pass HOME to UTM"},
                            {"target","table_home_transit"},{"solver","ompl"}};
  stages.insert(stages.end() - 1, transit);
  rebot_bt::require(rebot_bt::validate_table_regrasp_stages(stages) == 3, "Second HOME moved table entry");
  stages[stages.size()-2]["solver"] = "cartesian";
  expect_rejection([&] { rebot_bt::validate_table_regrasp_stages(stages); });
  stages.erase(stages.end() - 2);
  stages.erase(stages.begin() + 1, stages.begin() + 3);
  rebot_bt::require(rebot_bt::validate_table_regrasp_stages(stages) == 1, "Wrong direct boundary");
  std::swap(stages[3], stages[4]);
  expect_rejection([&] { rebot_bt::validate_table_regrasp_stages(stages); });
  std::swap(stages[3], stages[4]);
  stages[6]["solver"] = "cartesian";
  expect_rejection([&] { rebot_bt::validate_table_regrasp_stages(stages); });
  stages[6]["solver"] = "seeded_ompl";
  stages.erase(stages.begin() + 12);
  expect_rejection([&] { rebot_bt::validate_table_regrasp_stages(stages); });
}
