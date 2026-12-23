#pragma once
#include <rviz_default_plugins/tools/interaction/interaction_tool.hpp>

namespace rebot_rviz_controls {
// Static UTM geometry has a context menu, but is never a movable goal handle.
class UtmInteract : public rviz_default_plugins::tools::InteractionTool {
  Q_OBJECT
public:
  int processMouseEvent(rviz_common::ViewportMouseEvent& event) override;
  void deactivate() override;
private:
  bool camera_drag_=false;
};
}
