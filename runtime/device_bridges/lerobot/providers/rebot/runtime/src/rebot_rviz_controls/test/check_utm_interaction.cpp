#include <QApplication>
#include <QMenu>
#include <QMouseEvent>
#include <QTest>
#include <QTimer>
#include <QWheelEvent>
#include <OgreSceneManager.h>
#include <OgreSceneNode.h>
#include <rclcpp/rclcpp.hpp>
#include <rviz_common/render_panel.hpp>
#include <rviz_common/ros_integration/ros_node_abstraction.hpp>
#include <rviz_common/tool.hpp>
#include <rviz_common/tool_manager.hpp>
#include <rviz_common/view_manager.hpp>
#include <rviz_common/view_controller.hpp>
#include <rviz_common/visualization_manager.hpp>
#include <rviz_common/viewport_mouse_event.hpp>
#include <rviz_rendering/render_window.hpp>
#include <rviz_default_plugins/displays/interactive_markers/interactive_marker.hpp>
#include <visualization_msgs/msg/interactive_marker.hpp>
#include <cstdlib>
#include <memory>

// Exercise real RViz picking, Orbit and context menus in a private Xvfb display.
class CheckUtmInteraction : public QObject {
  Q_OBJECT
  using Marker=rviz_default_plugins::displays::InteractiveMarker;
  using Control=visualization_msgs::msg::InteractiveMarkerControl;
  std::shared_ptr<rviz_common::ros_integration::RosNodeAbstraction> node;
  std::unique_ptr<rviz_common::RenderPanel> panel;
  std::unique_ptr<rviz_common::VisualizationManager> manager;
  std::unique_ptr<Marker> marker;
  rviz_common::Tool* tool=nullptr;

  void createMarker(const std::string& name="qm100t", int mode=Control::BUTTON) {
    marker.reset();
    marker=std::make_unique<Marker>(manager->getSceneManager()->getRootSceneNode(),manager.get());
    visualization_msgs::msg::InteractiveMarker msg;
    msg.header.frame_id="world";msg.name=name;msg.scale=1;msg.pose.orientation.w=1;
    Control control;control.name="utm_menu";control.interaction_mode=mode;
    control.always_visible=true;control.orientation.w=1;
    visualization_msgs::msg::Marker cube;cube.type=cube.CUBE;
    cube.pose.orientation.w=1;cube.scale.x=cube.scale.y=cube.scale.z=1;
    cube.color.r=.7;cube.color.g=.7;cube.color.b=.7;cube.color.a=1;
    control.markers.push_back(cube);msg.controls.push_back(control);
    visualization_msgs::msg::MenuEntry entry;entry.id=1;entry.title="Reconnect";
    msg.menu_entries.push_back(entry);entry.id=2;entry.title="Input range (mm)";
    msg.menu_entries.push_back(entry);marker->processMessage(msg);
    QTest::qWait(200);
  }

  void mouse(QEvent::Type type, Qt::MouseButton button, Qt::MouseButtons held,
             int x=320,int y=240,int old_x=320,int old_y=240,
             Qt::KeyboardModifiers modifiers=Qt::NoModifier) {
    QMouseEvent raw(type,QPointF(x,y),button,held,modifiers);
    rviz_common::ViewportMouseEvent event(panel.get(),&raw,old_x,old_y);
    tool->processMouseEvent(event);QTest::qWait(45);
  }
  double property(const char* name) {
    return manager->getViewManager()->getCurrent()->subProp(name)->getValue().toDouble();
  }
private Q_SLOTS:
  void initTestCase() {
    node=std::make_shared<rviz_common::ros_integration::RosNodeAbstraction>("utm_interaction_test");
    panel=std::make_unique<rviz_common::RenderPanel>();panel->resize(640,480);
    panel->getRenderWindow()->initialize();
    manager=std::make_unique<rviz_common::VisualizationManager>(panel.get(),node,nullptr,node->get_raw_node()->get_clock());
    panel->initialize(manager.get());manager->initialize();manager->setFixedFrame("world");
    const char* plugin=std::getenv("UTM_INTERACT_PLUGIN");
    tool=manager->getToolManager()->addTool(plugin?plugin:"rviz_default_plugins/Interact");
    manager->getToolManager()->setCurrentTool(tool);
    panel->show();manager->startUpdate();QTest::qWait(350);
  }
  void init() {
    manager->getViewManager()->setCurrentViewControllerType("rviz_default_plugins/Orbit");
    auto view=manager->getViewManager()->getCurrent();
    view->subProp("Distance")->setValue(3.);view->subProp("Yaw")->setValue(.7);view->subProp("Pitch")->setValue(.5);
    tool->deactivate();tool->activate();createMarker();
  }
  void cleanup() {
    if(auto popup=QApplication::activePopupWidget())popup->close();
    marker.reset();
  }
  void cleanupTestCase() {
    manager->stopUpdate();manager.reset();panel.reset();node.reset();
  }
  void leftDragOrbitsOverUtmAndNeverMovesUtm() {
    const double yaw=property("Yaw");const auto position=marker->getPosition();
    mouse(QEvent::MouseButtonPress,Qt::LeftButton,Qt::LeftButton);
    mouse(QEvent::MouseMove,Qt::NoButton,Qt::LeftButton,370,260);
    mouse(QEvent::MouseButtonRelease,Qt::LeftButton,Qt::NoButton,370,260,370,260);
    QVERIFY2(std::abs(property("Yaw")-yaw)>.05,"UTM swallowed the Orbit drag");
    QVERIFY((marker->getPosition()-position).length()<1e-6);
    QVERIFY(!panel->contextMenuVisible());
  }
  void rightClickKeepsUtmMenu() {
    const double yaw=property("Yaw");
    bool visible=false;QStringList labels;
    mouse(QEvent::MouseButtonPress,Qt::RightButton,Qt::RightButton);
    QTimer::singleShot(100,[&]{
      visible=panel->contextMenuVisible();
      if(auto menu=qobject_cast<QMenu*>(QApplication::activePopupWidget())) {
        for(auto action:menu->actions())labels<<action->text().trimmed();
        menu->close();
      }
    });
    mouse(QEvent::MouseButtonRelease,Qt::RightButton,Qt::NoButton);
    QTRY_VERIFY(visible);
    QVERIFY(labels.contains("Reconnect"));QVERIFY(labels.contains("Input range (mm)"));
    QCOMPARE(property("Yaw"),yaw);
  }
  void wheelZoomsOverUtm() {
    const double distance=property("Distance");
    mouse(QEvent::MouseMove,Qt::NoButton,Qt::NoButton);
    QWheelEvent raw(QPointF(320,240),QPointF(320,240),QPoint(),QPoint(0,120),
                    Qt::NoButton,Qt::NoModifier,Qt::NoScrollPhase,false);
    rviz_common::ViewportMouseEvent event(panel.get(),&raw,320,240);
    tool->processMouseEvent(event);QTest::qWait(50);
    QVERIFY(std::abs(property("Distance")-distance)>.01);
  }
  void robotGoalStillDragsWithoutOrbit() {
    createMarker("robot_goal",Control::MOVE_PLANE);
    const double yaw=property("Yaw");const auto position=marker->getPosition();
    mouse(QEvent::MouseButtonPress,Qt::LeftButton,Qt::LeftButton);
    mouse(QEvent::MouseMove,Qt::NoButton,Qt::LeftButton,370,260);
    mouse(QEvent::MouseButtonRelease,Qt::LeftButton,Qt::NoButton,370,260,370,260);
    QCOMPARE(property("Yaw"),yaw);
    QVERIFY((marker->getPosition()-position).length()>.01);
  }
};

int main(int argc,char** argv) {
  if(!std::getenv("ROS_DOMAIN_ID") || std::string(std::getenv("ROS_DOMAIN_ID"))!="187")return 2;
  rclcpp::init(argc,argv);QApplication app(argc,argv);CheckUtmInteraction test;
  int result=QTest::qExec(&test,argc,argv);rclcpp::shutdown();return result;
}
#include "check_utm_interaction.moc"
