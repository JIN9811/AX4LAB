#include "rebot_rviz_controls/utm_interact.hpp"
#include <pluginlib/class_list_macros.hpp>
#include <rviz_common/render_panel.hpp>
#include <rviz_default_plugins/displays/interactive_markers/interactive_marker.hpp>
#include <rviz_default_plugins/displays/interactive_markers/interactive_marker_control.hpp>

namespace rebot_rviz_controls {
void UtmInteract::deactivate() {
  camera_drag_=false;
  InteractionTool::deactivate();
}

int UtmInteract::processMouseEvent(rviz_common::ViewportMouseEvent& event) {
  if(event.panel->contextMenuVisible())return 0;
  // Once a camera gesture starts, crossing a robot handle must not move it.
  if(camera_drag_) {
    const int flags=move_tool_.processMouseEvent(event);
    if(event.buttons_down==Qt::NoButton)camera_drag_=false;
    return flags;
  }
  // Pick at the start, so the first click does not depend on a preceding hover.
  if((event.type==QEvent::MouseButtonPress || event.type==QEvent::Wheel) &&
     !isMouseEventDragging(event))updateFocus(event);
  auto control=std::dynamic_pointer_cast<rviz_default_plugins::displays::InteractiveMarkerControl>(
      focused_object_.lock());
  const bool utm=control && control->getParent()->getName()=="qm100t" &&
      control->getName()=="utm_menu" &&
      control->getInteractionMode()==visualization_msgs::msg::InteractiveMarkerControl::BUTTON;
  const bool wheel=event.type==QEvent::Wheel && event.buttons_down==Qt::NoButton;
  if(utm && (event.leftDown() || event.middleDown() || wheel)) {
    camera_drag_=!wheel;
    auto defocus=event;defocus.type=QEvent::FocusOut;
    control->handleMouseEvent(defocus);focused_object_.reset();
    return move_tool_.processMouseEvent(event);
  }
  // Preserve RViz's right-click menus and all other interactive-marker tools.
  return InteractionTool::processMouseEvent(event);
}
}
PLUGINLIB_EXPORT_CLASS(rebot_rviz_controls::UtmInteract,rviz_common::Tool)
