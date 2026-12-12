#include "rebot_rviz_controls/home_panel.hpp"
#include <QApplication>
#include <QCheckBox>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QPushButton>
#include <QTest>
#include <QTimer>
#include <std_srvs/srv/set_bool.hpp>
#include <cstdlib>

namespace {
using Trigger=std_srvs::srv::Trigger;
using SetBool=std_srvs::srv::SetBool;
struct Backend {
  rclcpp::Node::SharedPtr node=rclcpp::Node::make_shared("test_recovery_panel_backend");
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr recovery_pub,home_pub;
  rclcpp::Service<Trigger>::SharedPtr start,cancel,status,home;
  rclcpp::Service<SetBool>::SharedPtr config;
  QTimer timer;
  bool enabled=false,busy=false,available=true,accept_config=true,drop_start=false,drop_cancel=false,publish=true,reply_status=true;
  bool home_busy=false;
  int starts=0,cancels=0,configs=0,status_reads=0,homes=0;
  QString phase="READY",message="Recovery ready";
  QJsonObject state() const {
    const double now=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
    return {{"enabled",enabled},{"available",available},{"busy",busy},{"phase",phase},{"message",message},
            {"incident_id","incident-1"},{"attempt_id",starts?"attempt-1":""},{"timestamp",now}};
  }
  Backend() {
    recovery_pub=node->create_publisher<std_msgs::msg::String>("/planning/recovery/status",rclcpp::QoS(1).transient_local());
    home_pub=node->create_publisher<std_msgs::msg::String>("/grasp_search/status",rclcpp::QoS(1).transient_local());
    config=node->create_service<SetBool>("/planning/recovery/config",
      [this](const SetBool::Request::SharedPtr req,SetBool::Response::SharedPtr res){
        ++configs;res->success=accept_config;res->message=accept_config?"Persisted":"Persistence failed";
        if(accept_config)enabled=req->data;
      });
    start=node->create_service<Trigger>("/planning/recovery/start",
      [this](std::shared_ptr<rmw_request_id_t> header,Trigger::Request::SharedPtr){
        ++starts;busy=true;available=false;phase="RECOVERING";message="Supporting healthy motors";
        if(!drop_start){Trigger::Response res;res.success=true;res.message="Accepted";start->send_response(*header,res);}
      });
    cancel=node->create_service<Trigger>("/planning/recovery/cancel",
      [this](std::shared_ptr<rmw_request_id_t> header,Trigger::Request::SharedPtr){
        ++cancels;if(drop_cancel)return;
        busy=false;available=false;phase="CANCELED";message="Recovery canceled";
        Trigger::Response res;res.success=true;cancel->send_response(*header,res);
      });
    status=node->create_service<Trigger>("/planning/recovery/status",
      [this](std::shared_ptr<rmw_request_id_t> header,Trigger::Request::SharedPtr){
        ++status_reads;if(!reply_status)return;
        Trigger::Response res;res.success=true;res.message=QJsonDocument(state()).toJson(QJsonDocument::Compact).toStdString();
        status->send_response(*header,res);
      });
    home=node->create_service<Trigger>("/grasp_search/home_both",
      [this](const Trigger::Request::SharedPtr,Trigger::Response::SharedPtr res){++homes;res->success=true;});
    QObject::connect(&timer,&QTimer::timeout,[this]{
      rclcpp::spin_some(node);
      if(!publish)return;
      const auto current=state();std_msgs::msg::String msg;
      msg.data=QJsonDocument(current).toJson(QJsonDocument::Compact).toStdString();recovery_pub->publish(msg);
      QJsonObject hs{{"busy",home_busy},{"recovery_required",false},{"timestamp",current["timestamp"]},
                     {"phase","IDLE"},{"detail","Home ready"}};
      msg.data=QJsonDocument(hs).toJson(QJsonDocument::Compact).toStdString();home_pub->publish(msg);
    });timer.start(40);
  }
};
}

class CheckRecoveryPanel : public QObject {
  Q_OBJECT
private Q_SLOTS:
  void confirmedSettingAndRejectedPersistenceNeverStartRecovery() {
    Backend backend;backend.enabled=true;
    rebot_rviz_controls::HomePanel panel;
    auto enabled=panel.findChild<QCheckBox*>("recovery_enabled");
    auto recover=panel.findChild<QPushButton*>("recover_home_button");
    auto status=panel.findChild<QLabel*>("recovery_status");
    QVERIFY2(enabled && recover && status,"Recovery controls must be in the existing HomePanel");
    QVERIFY(!enabled->isEnabled());
    QTRY_VERIFY_WITH_TIMEOUT(enabled->isEnabled() && enabled->isChecked(),5000);
    QCOMPARE(backend.configs,0);QCOMPARE(backend.starts,0);
    backend.accept_config=false;
    QTest::mouseClick(enabled,Qt::LeftButton);
    QVERIFY(enabled->isChecked()); // An unconfirmed click must not change the persisted indicator.
    QTRY_COMPARE_WITH_TIMEOUT(backend.configs,1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("Persistence failed"),3000);
    QVERIFY(enabled->isChecked());QCOMPARE(backend.starts,0);
    backend.accept_config=true;
    QTRY_VERIFY_WITH_TIMEOUT(enabled->isEnabled(),3000);
    QTest::mouseClick(enabled,Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(!enabled->isChecked() && enabled->isEnabled(),3000);
    QCOMPARE(backend.configs,2);QCOMPARE(backend.starts,0);
    QTest::mouseClick(enabled,Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(enabled->isChecked() && enabled->isEnabled(),3000);
    QCOMPARE(backend.configs,3);QCOMPARE(backend.starts,0);
  }
  void manualRecoveryLocksHomeAndCancelUsesConfirmedStatus() {
    Backend backend;
    rebot_rviz_controls::HomePanel panel;
    auto enabled=panel.findChild<QCheckBox*>("recovery_enabled");
    auto recover=panel.findChild<QPushButton*>("recover_home_button");
    auto cancel=panel.findChild<QPushButton*>("recovery_cancel_button");
    auto home=panel.findChild<QPushButton*>("go_home_button");
    auto status=panel.findChild<QLabel*>("recovery_status");
    QVERIFY(enabled && recover && cancel && home && status);
    QTRY_VERIFY_WITH_TIMEOUT(recover->isEnabled() && home->isEnabled(),5000);
    QVERIFY(!enabled->isChecked());QVERIFY(!cancel->isEnabled());
    QTest::mouseClick(recover,Qt::LeftButton);QTest::mouseClick(recover,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(backend.starts,1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(cancel->isEnabled(),3000);
    QVERIFY(!home->isEnabled());QVERIFY(!recover->isEnabled());
    QTest::mouseClick(cancel,Qt::LeftButton);QTest::mouseClick(cancel,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(backend.cancels,1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("CANCELED") && home->isEnabled(),3000);
    QVERIFY(!cancel->isEnabled());QVERIFY(!recover->isEnabled());
    QCOMPARE(backend.homes,0);QCOMPARE(backend.configs,0);
  }
  void unknownStartIsReadBackWithoutDuplicateAndStaleControlsDisable() {
    Backend backend;backend.drop_start=true;
    rebot_rviz_controls::HomePanel panel;
    auto enabled=panel.findChild<QCheckBox*>("recovery_enabled");
    auto recover=panel.findChild<QPushButton*>("recover_home_button");
    auto cancel=panel.findChild<QPushButton*>("recovery_cancel_button");
    auto home=panel.findChild<QPushButton*>("go_home_button");
    auto status=panel.findChild<QLabel*>("recovery_status");
    QVERIFY(enabled && recover && cancel && home && status);
    QTRY_VERIFY_WITH_TIMEOUT(recover->isEnabled(),5000);
    QTest::qWait(200);const int reads=backend.status_reads;
    QTest::mouseClick(recover,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(backend.starts,1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(backend.status_reads>reads,7500);
    QVERIFY(!recover->isEnabled());QVERIFY(!home->isEnabled());
    QTest::qWait(300);QCOMPARE(backend.starts,1);
    QTRY_VERIFY_WITH_TIMEOUT(cancel->isEnabled(),3000);
    backend.publish=false;backend.reply_status=false;
    QTRY_VERIFY_WITH_TIMEOUT(!enabled->isEnabled() && !cancel->isEnabled(),4000);
    QVERIFY(!recover->isEnabled());QVERIFY(!home->isEnabled());
    QVERIFY(status->text().contains("stale") || status->text().contains("unavailable"));
    QCOMPARE(backend.starts,1);
  }
  void unknownCancelCannotBeRepeatedBeforeConfirmedReadback() {
    Backend backend;backend.busy=true;backend.available=false;backend.drop_cancel=true;backend.reply_status=false;
    rebot_rviz_controls::HomePanel panel;
    auto cancel=panel.findChild<QPushButton*>("recovery_cancel_button");
    auto status=panel.findChild<QLabel*>("recovery_status");
    QVERIFY(cancel && status);
    QTRY_VERIFY_WITH_TIMEOUT(cancel->isEnabled(),5000);
    QTest::mouseClick(cancel,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(backend.cancels,1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("acknowledgement lost"),7500);
    QVERIFY(!cancel->isEnabled());
    QTest::mouseClick(cancel,Qt::LeftButton);QTest::qWait(150);
    QCOMPARE(backend.cancels,1);
  }
  void coordinatorAvailabilityAllowsRecoveryOfBusyPriorWork() {
    Backend backend;backend.home_busy=true;
    rebot_rviz_controls::HomePanel panel;
    auto enabled=panel.findChild<QCheckBox*>("recovery_enabled");
    auto recover=panel.findChild<QPushButton*>("recover_home_button");
    auto home=panel.findChild<QPushButton*>("go_home_button");
    QVERIFY(enabled && recover && home);
    QTRY_VERIFY_WITH_TIMEOUT(enabled->isEnabled(),5000);
    QVERIFY(!home->isEnabled());
    QVERIFY(recover->isEnabled()); // The coordinator owns aborting the previous task.
    QTest::mouseClick(recover,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(backend.starts,1,3000);
    QCOMPARE(backend.homes,0);
  }
};
int main(int argc,char** argv) {
  if(!std::getenv("ROS_DOMAIN_ID") || std::string(std::getenv("ROS_DOMAIN_ID"))!="178")return 2;
  rclcpp::init(argc,argv);QApplication app(argc,argv);CheckRecoveryPanel test;
  const int result=QTest::qExec(&test,argc,argv);rclcpp::shutdown();return result;
}
#include "check_recovery_panel.moc"
