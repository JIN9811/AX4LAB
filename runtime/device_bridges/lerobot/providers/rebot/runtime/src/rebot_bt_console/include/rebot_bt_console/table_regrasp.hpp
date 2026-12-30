#pragma once
#include "rebot_bt_console/validation.hpp"
#include <nlohmann/json.hpp>
#include <array>
#include <cmath>

namespace rebot_bt {

struct TableRegraspStep {
  const char* name;
  const char* solver;  // Scene actions have no trajectory or phase.
  const char* phase;
};

inline constexpr std::array<TableRegraspStep, 12> table_regrasp_steps{{
    {"table_carry", "seeded_ompl", "TABLE_CARRY"},
    {"table_place", "cartesian", "TABLE_PLACE"},
    {"table_open", "joint", "TABLE_RELEASE"},
    {"table_detach", nullptr, nullptr},
    {"table_retreat", "cartesian", "TABLE_RETREAT"},
    {"table_pregrasp", "seeded_ompl", "TABLE_PREGRASP"},
    {"table_allow_contact", nullptr, nullptr},
    {"table_grasp", "cartesian", "TABLE_GRASP"},
    {"table_close", "joint", "TABLE_CLOSE"},
    {"table_attach", nullptr, nullptr},
    {"table_lift", "cartesian", "TABLE_LIFT"},
    {"restore_table_collision", nullptr, nullptr},
}};

inline void validate_table_regrasp(const nlohmann::json& config) {
  const auto finite = [](const nlohmann::json& value) {
    return value.is_number() && std::isfinite(value.get<double>());
  };
  require(config.is_object() && config.size() == 3 && config.contains("axis") &&
          (config["axis"] == "x" || config["axis"] == "y") &&
          config.contains("point_xy_m") && config["point_xy_m"].is_array() &&
          config["point_xy_m"].size() == 2 && finite(config["point_xy_m"][0]) &&
          finite(config["point_xy_m"][1]) && config.contains("print_yaw_deg") &&
          finite(config["print_yaw_deg"]), "Invalid MTC table regrasp geometry");
}

// The gripper may only change attachment at the authored release and grasp.
// Use the semantic targets here, so GUI labels and IDs remain editable.
inline size_t validate_table_regrasp_stages(const nlohmann::json& stages) {
  size_t carry = 0;
  while (carry < stages.size() && stages[carry].value("target", "") != "carry") ++carry;
  require(carry < stages.size(), "Missing UTM carry after table regrasp");
  // Older graphs go directly to carry. A second named HOME belongs after
  // the table contact allowance is restored, with the new grip attached.
  if (carry && stages[carry - 1].value("target", "") == "table_home_transit") {
    const auto& home = stages[--carry];
    require(home.size() == 4 && home.value("solver", "") == "ompl",
            "Table HOME transit requires the named arm goal");
  }
  require(carry >= table_regrasp_steps.size(),
          "Missing table regrasp before UTM carry");
  const size_t begin = carry - table_regrasp_steps.size();
  auto previous = begin;
  if (previous && stages[previous - 1].value("target", "") == "home_transit") --previous;
  if (previous && stages[previous - 1].value("target", "") == "base_transit") --previous;
  require(previous && stages[previous - 1].value("action", "") == "restore_scale_collision",
          "Table regrasp must follow the scale withdrawal");
  for (size_t i = 0; i < table_regrasp_steps.size(); ++i) {
    const auto& expected = table_regrasp_steps[i];
    const auto& stage = stages[begin + i];
    require(expected.solver ?
            stage.size() == 4 && stage.value("target", "") == expected.name &&
                stage.value("solver", "") == expected.solver :
            stage.size() == 3 && stage.value("action", "") == expected.name,
            std::string("Invalid MTC table regrasp stage, expected ") + expected.name);
  }
  return begin;
}

}  // namespace rebot_bt
