#include "rebot_rviz_controls/home_panel.hpp"
#include "rebot_rviz_controls/display_retention.hpp"
#include <QApplication>
#include <QComboBox>
#include <QPushButton>
#include <QLabel>
#include <QTimer>
#include <QToolButton>
#include <QScrollArea>
#include <rcl_interfaces/srv/set_parameters_atomically.hpp>
#include <QTest>
#include <QJsonDocument>
#include <QJsonArray>
#include <QJsonObject>
#include <QLocalServer>
#include <QTemporaryDir>
#include <QTcpServer>
#include <QTcpSocket>
#include <rclcpp/rclcpp.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <std_msgs/msg/string.hpp>
#include <cstdlib>

class CheckHomePanel : public QObject {
  Q_OBJECT
private Q_SLOTS:
  void memoryReclaimWaitsForIdleSearchAndWholeTask() {
    auto node=rclcpp::Node::make_shared("test_idle_memory");
    auto state=node->create_publisher<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local());
    auto events=node->create_publisher<std_msgs::msg::String>("/bt_console/events",20);
    bool busy=true;
    QTimer publish;
    connect(&publish,&QTimer::timeout,[&] {
      std_msgs::msg::String msg;
      const double now=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
      msg.data=QJsonDocument(QJsonObject{{"busy",busy},{"timestamp",now},{"recovery_required",false}}).toJson(QJsonDocument::Compact).toStdString();
      state->publish(msg);rclcpp::spin_some(node);
    });publish.start(40);
    rebot_rviz_controls::HomePanel panel;
    auto* reclaim=panel.findChild<QTimer*>("idle_memory_reclaim");
    QVERIFY(reclaim);QVERIFY(reclaim->isSingleShot());QCOMPARE(reclaim->interval(),10000);
    QTest::qWait(250);QVERIFY(!reclaim->isActive());
    busy=false;QTRY_VERIFY_WITH_TIMEOUT(reclaim->isActive(),2000);
    auto event=[&](const char* status) {
      std_msgs::msg::String msg;msg.data=QJsonDocument(QJsonObject{{"event","run"},{"run_id","memory-test"},
        {"status",status},{"message","MTC planning SUCCESS"}}).toJson(QJsonDocument::Compact).toStdString();events->publish(msg);
    };
    event("RUNNING");QTRY_VERIFY_WITH_TIMEOUT(!reclaim->isActive(),2000);
    QTest::qWait(200);QVERIFY(!reclaim->isActive()); // Search idle is not whole-task idle.
    event("SUCCESS");QTRY_VERIFY_WITH_TIMEOUT(reclaim->isActive(),2000);
    busy=true;QTRY_VERIFY_WITH_TIMEOUT(!reclaim->isActive(),2000);
  }
  void completedVisualsAreReleasedWithoutDroppingPlansOrPausedWork() {
    rebot_rviz_controls::DisplayRetention retention;
    auto event=[](const QString& id,const QString& status,const QString& message="") {
      return QJsonObject{{"event","run"},{"run_id",id},{"status",status},{"message",message}};
    };
    QVERIFY(!retention.consume(event("old","SUCCESS","MTC task SUCCESS")));
    for(int i=0;i<100;++i) {
      const auto id=QString::number(i);
      QVERIFY(!retention.consume(event(id,"RUNNING")));
      QVERIFY(!retention.consume(QJsonObject{{"event","pause"},{"run_id",id},{"status","PAUSED"}}));
      QVERIFY(retention.consume(event(id,"SUCCESS","MTC task SUCCESS")));
      QVERIFY(!retention.consume(event(id,"SUCCESS","MTC task SUCCESS")));
    }
    QVERIFY(!retention.consume(event("plan","RUNNING")));
    QVERIFY(!retention.consume(event("plan","SUCCESS","MTC planning SUCCESS")));
    QVERIFY(!retention.consume(event("failed","RUNNING")));
    QVERIFY(!retention.consume(event("failed","FAILURE","MTC task FAILURE")));
  }
  void visionControlsTrackFramesAndShareCameraService() {
    using Config=rcl_interfaces::srv::SetParametersAtomically;
    auto node=rclcpp::Node::make_shared("test_vision_controls");
    auto pub=node->create_publisher<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local());
    QJsonObject cameras;
    const QStringList ids{"d555","d405_left","d405_right"};
    for(const auto& id:ids)cameras[id]=QJsonObject{{"mode","connected"},{"state","streaming"},{"in_use",false}};
    bool publishing=true,busy=false;
    QStringList calls;
    auto service=node->create_service<Config>("/grasp_search/cameras/config",
      [&](const Config::Request::SharedPtr req, Config::Response::SharedPtr res){
        QString id,mode;
        for(const auto& p:req->parameters){
          if(p.name=="camera")id=QString::fromStdString(p.value.string_value);
          if(p.name=="mode")mode=QString::fromStdString(p.value.string_value);
        }
        calls<<id+":"+mode;
        cameras[id]=QJsonObject{{"mode",mode},{"state",mode=="disabled"?"disabled":"connecting"},{"in_use",false}};
        res->result.successful=true;
      });
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{
      rclcpp::spin_some(node);if(!publishing)return;
      const double now=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
      for(const auto& id:ids){auto c=cameras[id].toObject();if(c["state"]=="streaming")c["last_frame_at"]=now-.1;cameras[id]=c;}
      QJsonObject state{{"busy",busy},{"recovery_required",false},{"timestamp",now},
        {"camera_status",QJsonObject{{"available",true},{"timestamp",now},{"cameras",cameras}}}};
      std_msgs::msg::String msg;msg.data=QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString();pub->publish(msg);
    });timer.start(40);
    rebot_rviz_controls::HomePanel panel;
    QVERIFY(panel.findChild<QScrollArea*>("robot_controls_scroll"));
    for(const auto& id:{"home","motor","recovery","vision","alignment"}){
      auto toggle=panel.findChild<QToolButton*>(QString(id)+"_section_toggle");
      QVERIFY(toggle);QVERIFY(toggle->isCheckable());
    }
    for(const auto& id:ids){
      auto* off=panel.findChild<QPushButton*>("camera_"+id+"_disconnect");
      auto* on=panel.findChild<QPushButton*>("camera_"+id+"_connect");
      auto* status=panel.findChild<QLabel*>("camera_"+id+"_status");
      QVERIFY(off&&on&&status);
      QTRY_VERIFY_WITH_TIMEOUT(off->isEnabled()&&status->text().contains("Receiving"),3000);
      QVERIFY(!on->isEnabled());
      QTest::mouseClick(off,Qt::LeftButton);
      QTRY_VERIFY_WITH_TIMEOUT(on->isEnabled()&&status->text().contains("Disconnected"),3000);
      QTest::mouseClick(on,Qt::LeftButton);
      QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("Connecting"),3000);
      QVERIFY(calls.contains(id+":disabled")&&calls.contains(id+":connected"));
    }
    auto* off=panel.findChild<QPushButton*>("camera_d405_right_disconnect");
    auto* on=panel.findChild<QPushButton*>("camera_d405_right_connect");
    auto* status=panel.findChild<QLabel*>("camera_d405_right_status");
    cameras["d405_right"]=QJsonObject{{"mode","connected"},{"state","error"},{"error","USB missing"}};
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("USB missing")&&on->isEnabled(),3000);
    busy=true;QTRY_VERIFY_WITH_TIMEOUT(!off->isEnabled()&&!on->isEnabled(),3000);
    busy=false;publishing=false;
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("Status unavailable"),4500);
    QVERIFY(!off->isEnabled()&&!on->isEnabled());QCOMPARE(calls.size(),6);
  }
  void motorControlsFollowFaultAndUsePlanningRearm() {
    using SetBool = std_srvs::srv::SetBool;
    using Trigger = std_srvs::srv::Trigger;
    auto node = rclcpp::Node::make_shared("test_motor_controls");
    auto publisher = node->create_publisher<std_msgs::msg::String>("/hardware/output_status", 1);
    QString fault = "left motor 4: over-temperature";
    bool feedback_reset = false;
    QString isolated;
    bool partial = false;
    bool enabled = true;
    bool hold = true;
    bool publishing = true;
    bool rearm_ready = false;
    QStringList requests;
    auto torque = node->create_service<SetBool>("/hardware/torque/both",
      [&](const SetBool::Request::SharedPtr request, SetBool::Response::SharedPtr response) {
        enabled = request->data;
        requests << (enabled ? "on" : "off");
        response->success = true;
      });
    auto reset = node->create_service<Trigger>("/hardware/reset_errors/both",
      [&](const Trigger::Request::SharedPtr, Trigger::Response::SharedPtr response) {
        requests << "reset";
        fault.clear();
        response->success = true;
      });
    auto reset_hold = node->create_service<Trigger>("/planning/recovery/hold/both",
      [&](const Trigger::Request::SharedPtr, Trigger::Response::SharedPtr response) {
        requests << "reset-hold";
        fault.clear();
        isolated.clear();
        response->success = true;
      });
    auto rearm = node->create_service<Trigger>("/planning/rearm",
      [&](const Trigger::Request::SharedPtr, Trigger::Response::SharedPtr response) {
        requests << "rearm";
        response->success = rearm_ready;
        response->message = rearm_ready ? "Planning rearmed" : "No fresh planning feedback";
        if (rearm_ready) hold = false;
      });
    QTimer timer;
    connect(&timer, &QTimer::timeout, [&] {
      rclcpp::spin_some(node);
      if (!publishing) return;
      const double now = std::chrono::duration<double>(
        std::chrono::system_clock::now().time_since_epoch()).count();
      const QJsonArray released = partial ? QJsonArray{"left"} : enabled ? QJsonArray{} : QJsonArray{"left", "right"};
      const QJsonObject state{{"timestamp", now}, {"enabled", enabled}, {"released_sides", released},
        {"fault", fault}, {"feedback_reset_available", feedback_reset},
        {"isolated_reset_side", isolated}, {"single_arm_reset", true},
        {"hold_requested", feedback_reset}, {"vr_mode", hold ? "HOLD" : "TELEOP"}};
      std_msgs::msg::String message;
      message.data = QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString();
      publisher->publish(message);
    });
    timer.start(40);

    rebot_rviz_controls::HomePanel panel;
    auto* on = panel.findChild<QPushButton*>("motor_torque_on");
    auto* off = panel.findChild<QPushButton*>("motor_torque_off");
    auto* clear = panel.findChild<QPushButton*>("motor_error_reset");
    auto* state = panel.findChild<QLabel*>("motor_status");
    auto* result = panel.findChild<QLabel*>("motor_request_status");
    QVERIFY2(on && off && clear && state && result, "Motor buttons and feedback must be present in Robot Home");
    QCOMPARE(on->text(), QString("Torque ON"));
    QCOMPARE(off->text(), QString("Torque OFF"));
    QCOMPARE(clear->text(), QString("Error Reset"));
    QVERIFY(!on->isEnabled() && !off->isEnabled() && !clear->isEnabled());
    QTRY_VERIFY_WITH_TIMEOUT(off->isEnabled() && state->text().contains(fault), 3000);
    QVERIFY(!clear->styleSheet().isEmpty());
    QVERIFY(!on->isEnabled() && !clear->isEnabled());
    QVERIFY(requests.empty());
    feedback_reset = true;
    fault = "CAN feedback timeout";
    QTRY_VERIFY_WITH_TIMEOUT(clear->isEnabled() && state->text().contains(fault), 3000);
    QTest::mouseClick(clear, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(!clear->isEnabled() && clear->styleSheet().isEmpty(), 3000);
    QCOMPARE(requests, QStringList{"reset"});
    QVERIFY(enabled);
    requests.clear();
    feedback_reset = false;
    isolated = "right";
    fault = "right motor 2 isolated";
    QTRY_VERIFY_WITH_TIMEOUT(clear->isEnabled() && state->text().contains(fault), 3000);
    QTest::mouseClick(clear, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(!clear->isEnabled() && clear->styleSheet().isEmpty(), 3000);
    QCOMPARE(requests, QStringList{"reset-hold"});
    QVERIFY(enabled);
    requests.clear();
    partial = true;
    fault = "left: stopped";
    QTRY_VERIFY_WITH_TIMEOUT(clear->isEnabled() && state->text().contains(fault), 3000);
    QTest::mouseClick(clear, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(clear->styleSheet().isEmpty(), 3000);
    QCOMPARE(requests, QStringList{"reset"});
    QVERIFY(enabled);
    requests.clear();
    partial = false;
    fault = "left motor 4: over-temperature";
    QTRY_VERIFY_WITH_TIMEOUT(!clear->isEnabled() && state->text().contains(fault), 3000);
    QTest::mouseClick(off, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(clear->isEnabled(), 3000);
    QVERIFY(!on->isEnabled());
    QTest::mouseClick(clear, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(on->isEnabled(), 3000);
    QVERIFY(clear->styleSheet().isEmpty());
    QTest::mouseClick(on, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(result->text().contains("No fresh planning feedback"), 3000);
    QVERIFY(state->text().contains("HOLD"));
    QCOMPARE(requests, (QStringList{"off", "reset", "on", "rearm"}));

    auto operator_rearm = node->create_service<Trigger>("/planning/operator_rearm",
      [&](const Trigger::Request::SharedPtr, Trigger::Response::SharedPtr response) {
        requests << "operator rearm";
        response->success = true;
        response->message = "Planning rearmed";
        hold = false;
      });
    auto probe = node->create_client<Trigger>("/planning/operator_rearm");
    QTRY_VERIFY_WITH_TIMEOUT(probe->service_is_ready(), 3000);
    QTRY_VERIFY_WITH_TIMEOUT(on->isEnabled(), 3000);
    QTest::mouseClick(on, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(state->text() == "Torque ON", 3000);
    QTRY_VERIFY_WITH_TIMEOUT(result->text() == "Planning rearmed", 3000);
    QVERIFY(!on->isEnabled());
    QCOMPARE(requests, (QStringList{"off", "reset", "on", "rearm", "on", "operator rearm"}));
    publishing = false;
    QTRY_VERIFY_WITH_TIMEOUT(!off->isEnabled(), 4000);
  }
  void motorControlsDistinguishOffFromMissingAcknowledgement() {
    using SetBool = std_srvs::srv::SetBool;
    auto node = rclcpp::Node::make_shared("test_motor_acks");
    auto publisher = node->create_publisher<std_msgs::msg::String>("/hardware/output_status", 1);
    int calls = 0;
    bool confirmed = false;
    auto torque = node->create_service<SetBool>("/hardware/torque/both",
      [&](const SetBool::Request::SharedPtr, SetBool::Response::SharedPtr response) {
        ++calls;
        response->success = true;
      });
    QTimer timer;
    connect(&timer, &QTimer::timeout, [&] {
      rclcpp::spin_some(node);
      const double now = std::chrono::duration<double>(
        std::chrono::system_clock::now().time_since_epoch()).count();
      QJsonObject state{{"timestamp", now}, {"enabled", calls > 0}, {"hold_requested", true},
        {"released_sides", calls ? QJsonArray{} : (confirmed ? QJsonArray{"left","right"} : QJsonArray{"right"})},
        {"off_unconfirmed", confirmed ? QJsonArray{} : QJsonArray{"left"}}, {"fault", ""}};
      std_msgs::msg::String message;
      message.data = QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString();
      publisher->publish(message);
    });
    timer.start(40);
    rebot_rviz_controls::HomePanel panel;
    auto* on = panel.findChild<QPushButton*>("motor_torque_on");
    auto* off = panel.findChild<QPushButton*>("motor_torque_off");
    auto* state = panel.findChild<QLabel*>("motor_status");
    auto* result = panel.findChild<QLabel*>("motor_request_status");
    QVERIFY(on && off && state && result);
    QTRY_VERIFY_WITH_TIMEOUT(off->isEnabled() && state->text().contains("unconfirmed"), 3000);
    QVERIFY(!on->isEnabled());
    confirmed = true;
    QTRY_VERIFY_WITH_TIMEOUT(on->isEnabled(), 3000);
    QTest::mouseClick(on, Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(result->text().contains("rearm service unavailable"), 3000);
    QVERIFY(state->text().contains("HOLD") && off->isEnabled());
    QCOMPARE(calls, 1);
  }
  void opensMtcEditorWithoutMotionServices() {
    QTemporaryDir runtime;
    QVERIFY(runtime.isValid());
    QLocalServer browser;
    QVERIFY(browser.listen(runtime.filePath("mtc-browser.sock")));
    rebot_rviz_controls::HomePanel panel;
    auto button=panel.findChild<QPushButton*>("open_mtc_editor");
    QVERIFY(button && button->isEnabled());
    QVERIFY(!panel.findChild<QPushButton*>("go_home_button")->isEnabled());
    const auto previous=qgetenv("REBOT_MTC_BROWSER_SOCKET");
    qputenv("REBOT_MTC_BROWSER_SOCKET",browser.fullServerName().toUtf8());
    QTest::mouseClick(button,Qt::LeftButton);
    if(previous.isNull())qunsetenv("REBOT_MTC_BROWSER_SOCKET");
    else qputenv("REBOT_MTC_BROWSER_SOCKET",previous);
    QTRY_VERIFY_WITH_TIMEOUT(browser.hasPendingConnections(),1000);
  }
  void alignmentUsesSelectedTargetAndReportsMoveItRevision() {
    QTcpServer server;
    QVERIFY(server.listen(QHostAddress::LocalHost));
    QStringList calls;
    QJsonObject posted;
    connect(&server, &QTcpServer::newConnection, this, [&] {
      auto* socket = server.nextPendingConnection();
      connect(socket, &QTcpSocket::readyRead, this, [&, socket, bytes=QByteArray()]() mutable {
        bytes += socket->readAll();
        const int body = bytes.indexOf("\r\n\r\n") + 4;
        if (body < 4) return;
        QByteArray result;
        const auto method = bytes.split(' ').front();
        if (method == "POST") {
          posted = QJsonDocument::fromJson(bytes.mid(body)).object();
          if (posted.isEmpty()) return;
          result = R"({"job":{"id":"one","status":"queued"}})";
        } else if (calls.isEmpty()) {
          result = R"({"revision":40,"bed_revision":1,"job":null})";
        } else {
          result = R"({"revision":40,"bed_revision":2,"job":{"id":"one","status":"partial","message":"Saved","revision":40,"bed_revision":2,"applied":["printer_right"]},"environments":{"moveit":{"current":true,"beds_current":true,"revision":40,"bed_revision":2}}})";
        }
        calls << QString::fromLatin1(method);
        socket->write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
          + QByteArray::number(result.size()) + "\r\n\r\n" + result);
        socket->disconnectFromHost();
      });
    });
    const auto original = qgetenv("REBOT_ALIGNMENT_URL");
    qputenv("REBOT_ALIGNMENT_URL", "http://127.0.0.1:" + QByteArray::number(server.serverPort()) + "/alignment");
    rebot_rviz_controls::HomePanel panel;
    if (original.isNull()) qunsetenv("REBOT_ALIGNMENT_URL");
    else qputenv("REBOT_ALIGNMENT_URL", original);
    auto* start = panel.findChild<QPushButton*>("align_workcell");
    auto* target = panel.findChild<QComboBox*>("alignment_target");
    QVERIFY(start && target);
    target->setCurrentIndex(target->findData("printer_right"));
    QTest::mouseClick(start, Qt::LeftButton);
    QVERIFY(!start->isEnabled());
    QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(), 4000);
    QCOMPARE(calls, (QStringList{"GET", "POST", "GET"}));
    QCOMPARE(posted.value("revision").toInt(), 40);
    QCOMPARE(posted.value("bed_revision").toInt(), 1);
    QCOMPARE(posted.value("targets").toArray(), (QJsonArray{"printer_right"}));
    QVERIFY(panel.findChild<QLabel*>("alignment_status")->text().contains("revision 40 / beds 2 applied"));
  }
  void lostAcknowledgementDoesNotResendAndRecoversFromFreshIdle() {
    auto node=rclcpp::Node::make_shared("test_home_lost_ack");
    auto pub=node->create_publisher<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local());
    bool busy=false;int requests=0;
    auto service=node->create_service<std_srvs::srv::Trigger>("/grasp_search/home_both",
      [&](std::shared_ptr<rmw_request_id_t>,std::shared_ptr<std_srvs::srv::Trigger::Request>){++requests;busy=true;});
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{
      rclcpp::spin_some(node);
      const double now=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
      QJsonObject state{{"busy",busy},{"recovery_required",false},{"timestamp",now},
                        {"phase",busy?"RETURN_HOME":"HOME_DONE"},{"detail","Test status"}};
      std_msgs::msg::String msg;msg.data=QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString();pub->publish(msg);
    });timer.start(40);
    rebot_rviz_controls::HomePanel panel;
    auto button=panel.findChild<QPushButton*>("go_home_button");auto status=panel.findChild<QLabel*>("home_status");
    QTRY_VERIFY_WITH_TIMEOUT(button->isEnabled(),5000);
    QTest::mouseClick(button,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(requests,1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("acknowledgement lost"),7500);
    QVERIFY(!button->isEnabled()); // Already accepted work may still be moving.
    busy=false;QTRY_VERIFY_WITH_TIMEOUT(button->isEnabled(),3000);
    QCOMPARE(requests,1); // No automatic retry after an uncertain response.
  }
  void deliveryBusyAndFailure() {
    auto node=rclcpp::Node::make_shared("test_home_backend");
    auto pub=node->create_publisher<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local());
    bool busy=false,accept=true,publishing=true;int requests[3]={0,0,0};
    std::vector<rclcpp::Service<std_srvs::srv::Trigger>::SharedPtr> services;
    const char* sides[]={"left","right","both"};
    for(int i=0;i<3;i++) services.push_back(node->create_service<std_srvs::srv::Trigger>(
      std::string("/grasp_search/home_")+sides[i],
      [&,i](const std::shared_ptr<std_srvs::srv::Trigger::Request>,std::shared_ptr<std_srvs::srv::Trigger::Response> res){
        ++requests[i];res->success=accept;res->message=accept?"accepted":"Owner not ready";busy=accept;
      }));
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{
      rclcpp::spin_some(node);
      if(publishing) {
        const double now=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
        QJsonObject status{{"busy",busy},{"recovery_required",false},{"timestamp",now},
                           {"phase",busy?"RETURN_HOME":"IDLE"},{"detail",busy?"Returning":"Ready"}};
        std_msgs::msg::String msg;msg.data=QJsonDocument(status).toJson(QJsonDocument::Compact).toStdString();pub->publish(msg);
      }
    });timer.start(40);
    rebot_rviz_controls::HomePanel panel;
    auto button=panel.findChild<QPushButton*>("go_home_button");
    auto selection=panel.findChild<QComboBox*>("home_arm");
    auto status=panel.findChild<QLabel*>("home_status");
    QVERIFY(button && selection && status);
    QVERIFY(!button->isEnabled());
    QTRY_VERIFY_WITH_TIMEOUT(button->isEnabled(),5000);
    QCOMPARE(requests[0]+requests[1]+requests[2],0); // Opening RViz never moves.
    selection->setCurrentIndex(selection->findData("right"));
    QTest::mouseClick(button,Qt::LeftButton);QTest::mouseClick(button,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(requests[1],1,3000);
    QTest::qWait(150);QVERIFY(!button->isEnabled());
    QCOMPARE(requests[0]+requests[2],0);
    busy=false;accept=false;
    QTRY_VERIFY_WITH_TIMEOUT(button->isEnabled(),3000);
    selection->setCurrentIndex(selection->findData("left"));
    QTest::mouseClick(button,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(requests[0],1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("Owner not ready"),3000);
    accept=true;
    selection->setCurrentIndex(selection->findData("both"));
    QTRY_VERIFY_WITH_TIMEOUT(button->isEnabled(),3000);
    QTest::mouseClick(button,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(requests[2],1,3000);
    busy=false;QTRY_VERIFY_WITH_TIMEOUT(button->isEnabled(),3000);
    publishing=false;
    QTRY_VERIFY_WITH_TIMEOUT(!button->isEnabled(),4000);
    QCOMPARE(requests[0]+requests[1]+requests[2],3);
  }
};
int main(int argc,char** argv) {
  if(!std::getenv("ROS_DOMAIN_ID") || std::string(std::getenv("ROS_DOMAIN_ID"))!="178")return 2;
  rclcpp::init(argc,argv);QApplication app(argc,argv);CheckHomePanel test;
  int result=QTest::qExec(&test,argc,argv);rclcpp::shutdown();return result;
}
#include "check_home_panel.moc"
