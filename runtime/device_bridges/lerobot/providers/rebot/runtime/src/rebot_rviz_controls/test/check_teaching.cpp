#include <rviz_common/panel.hpp>
#include "rebot_rviz_controls/trajectory_status.hpp"
#include <pluginlib/class_loader.hpp>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/string.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <std_srvs/srv/set_bool.hpp>
#include <rcl_interfaces/srv/set_parameters.hpp>
#include <moveit/warehouse/state_storage.hpp>
#include <warehouse_ros/database_loader.h>
#include <QApplication>
#include <QComboBox>
#include <QPushButton>
#include <QLineEdit>
#include <QLabel>
#include <QTimer>
#include <QTest>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonArray>
#include <QTemporaryDir>
#include <QProcess>
#include <QFileInfo>
#include <QCoreApplication>
#include <cmath>
#include <limits>

using Save = rcl_interfaces::srv::SetParameters;
using Teach = std_srvs::srv::SetBool;
static double wallNow() { return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count(); }
static QJsonObject hardwareStatus(const QString& phase="HOLD") {
  QJsonObject side{{"phase",phase},{"reason",""}};
  return {{"timestamp",wallNow()},{"enabled",true},{"fault",""},{"released_sides",QJsonArray{}},
          {"gravity_ready",true},{"teaching",QJsonObject{{"left",side},{"right",side}}}};
}
static sensor_msgs::msg::JointState measured(const rclcpp::Node::SharedPtr& node) {
  sensor_msgs::msg::JointState msg;msg.header.stamp=node->now();
  for(const auto& side:{"left","right"}) {
    for(int i=1;i<=6;++i) {msg.name.push_back(std::string(side)+"_joint"+std::to_string(i));msg.position.push_back((side==std::string("left")?1.:-1.)*i*.1);}
    msg.name.push_back(std::string(side)+"_gripper_joint1");msg.position.push_back(side==std::string("left")?-.023:.031);
    msg.name.push_back(std::string(side)+"_gripper_joint2");msg.position.push_back(side==std::string("left")?.024:-.032);
  }
  return msg;
}
static std::string robotDescription() {
  std::string urdf="<robot name='teaching_test'><link name='base'/>";
  for(const auto& side:{"left","right"}) {
    std::string parent="base";
    for(int i=1;i<=8;++i) {
      std::string name=std::string(side)+(i<=6?"_joint"+std::to_string(i):"_gripper_joint"+std::to_string(i-6));
      urdf+="<link name='"+name+"_link'/><joint name='"+name+"' type='revolute'><parent link='"+parent+"'/><child link='"+name+"_link'/><axis xyz='0 0 1'/><limit lower='-10' upper='10' effort='10' velocity='1'/></joint>";
      parent=name+"_link";
    }
  }
  return urdf+"</robot>";
}
class CheckTeaching : public QObject {
  Q_OBJECT
  pluginlib::ClassLoader<rviz_common::Panel> loader_{"rviz_common","rviz_common::Panel"};
private Q_SLOTS:
  // Catches panel missing from plugin exports before any implementation exists.
  void pluginAvailable() {QVERIFY2(loader_.isClassAvailable("rebot_rviz_controls/TeachingPanel"),"Teaching panel not exported");}
  void recordingStatusRejectsOlderRevisionTimestampAndRetiredInstance() {
    rebot_rviz_controls::TrajectoryStatus snapshot;
    QJsonObject current{{"recording",false},{"id","take-1"},{"name","take"},{"arm","left"},{"samples",20},{"duration_s",.4},
      {"message","Saved"},{"outcome","saved"},{"instance_id","one"},{"revision",3},{"timestamp",wallNow()}};
    auto update=[&](const QJsonObject& state){snapshot.update(QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString());};
    update(current);QVERIFY(snapshot.fresh());const auto received=snapshot.received;
    auto old=current;old["recording"]=true;old["revision"]=2;old["timestamp"]=current["timestamp"].toDouble()+.01;update(old);
    QCOMPARE(snapshot.state["revision"].toInt(),3);QVERIFY(!snapshot.recording());QVERIFY(snapshot.received==received);
    old=current;old["timestamp"]=current["timestamp"].toDouble()-.01;update(old);QVERIFY(snapshot.received==received);
    auto restarted=current;restarted["instance_id"]="two";restarted["revision"]=0;restarted["timestamp"]=current["timestamp"].toDouble()+.02;update(restarted);
    QCOMPARE(snapshot.state["instance_id"].toString(),QString("two"));update(current);QCOMPARE(snapshot.state["instance_id"].toString(),QString("two"));
    snapshot.update("malformed");QVERIFY(!snapshot.fresh());
  }
  void recordingControlsWaitForAuthoritativeStatusWithoutHardwareCalls() {
    auto node=rclcpp::Node::make_shared("check_recording_panel");
    auto hardware=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
    auto joints=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
    auto recorded=node->create_publisher<std_msgs::msg::String>("/teaching/trajectory/status",rclcpp::QoS(1).transient_local());
    QJsonObject health=hardwareStatus("ACTIVE"),state{{"recording",false},{"id",""},{"name",""},{"arm",""},{"samples",0},{"duration_s",0.},{"message","Ready"},{"outcome","idle"},{"instance_id","test-recorder"},{"revision",0}};
    health["gravity_ready"]=false;health["tracking"]=QJsonObject{{"left",true},{"right",true}};
    bool publish=true,withhold=false;int calls=0,hardware_calls=0;
    auto motion=node->create_service<Teach>("/hardware/teach/both",[&](Teach::Request::SharedPtr,Teach::Response::SharedPtr r){++hardware_calls;r->success=true;});
    auto gripper=node->create_service<Teach>("/hardware/teach_gripper/left",[&](Teach::Request::SharedPtr,Teach::Response::SharedPtr r){++hardware_calls;r->success=true;});
    rclcpp::Service<Save>::SharedPtr recorder;
    recorder=node->create_service<Save>("/teaching/trajectory",[&](std::shared_ptr<rmw_request_id_t> header,Save::Request::SharedPtr request){
      ++calls;QVERIFY(!request->parameters.empty());
      const auto action=request->parameters.front().value.string_value;
      if(action=="start"){QCOMPARE(request->parameters.size(),size_t(3));QCOMPARE(request->parameters[1].value.string_value,std::string("moving fingers"));QCOMPARE(request->parameters[2].value.string_value,std::string("both"));}
      if(!withhold){Save::Response response;rcl_interfaces::msg::SetParametersResult result;result.successful=true;result.reason="accepted";response.results.push_back(result);recorder->send_response(*header,response);}
    });
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{rclcpp::spin_some(node);health["timestamp"]=wallNow();std_msgs::msg::String msg;msg.data=QJsonDocument(health).toJson(QJsonDocument::Compact).toStdString();hardware->publish(msg);joints->publish(measured(node));
      if(publish){state["timestamp"]=wallNow();msg.data=QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString();recorded->publish(msg);}});timer.start(20);
    auto panel=loader_.createSharedInstance("rebot_rviz_controls/TeachingPanel");
    auto record=panel->findChild<QPushButton*>("teaching_record");auto stop=panel->findChild<QPushButton*>("teaching_record_stop");auto cancel=panel->findChild<QPushButton*>("teaching_record_cancel");
    auto label=panel->findChild<QLabel*>("teaching_record_status");auto name=panel->findChild<QLineEdit*>("teaching_name");auto arm=panel->findChild<QComboBox*>("teaching_arm");
    QVERIFY(record && stop && cancel && label && name && arm);name->setText("moving fingers");QTRY_VERIFY_WITH_TIMEOUT(record->isEnabled(),6000);
    QTest::mouseClick(record,Qt::LeftButton);QTRY_COMPARE_WITH_TIMEOUT(calls,1,2000);QTest::qWait(120);QVERIFY(!record->isEnabled());QVERIFY(!stop->isEnabled());QVERIFY(!arm->isEnabled());
    state["recording"]=true;state["id"]="take-1";state["name"]="moving fingers";state["arm"]="both";state["revision"]=1;state["outcome"]="recording";state["samples"]=12;state["duration_s"]=.22;state["message"]="Recording";
    QTRY_VERIFY_WITH_TIMEOUT(stop->isEnabled(),2000);QVERIFY(!record->isEnabled());QVERIFY(!name->isEnabled());
    withhold=true;QTest::mouseClick(stop,Qt::LeftButton);QTRY_COMPARE_WITH_TIMEOUT(calls,2,2000);
    QTRY_VERIFY_WITH_TIMEOUT(label->text().contains("acknowledgement lost"),11500);QVERIFY(!record->isEnabled());QVERIFY(!stop->isEnabled());QCOMPARE(calls,2);
    state["recording"]=false;state["revision"]=2;state["outcome"]="saved";state["message"]="Saved moving fingers";
    QTRY_VERIFY_WITH_TIMEOUT(record->isEnabled() && label->text().contains("Saved moving fingers"),2000);QCOMPARE(hardware_calls,0);
    publish=false;QTRY_VERIFY_WITH_TIMEOUT(!record->isEnabled() && label->text().contains("unavailable",Qt::CaseInsensitive),3000);
  }
  void independentGripperButtonsUseTeachingService() {
    auto node=rclcpp::Node::make_shared("check_teaching_grippers");
    auto pub=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
    auto joints=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
    auto state=hardwareStatus("ACTIVE");bool publish=true,accept=true;int opens[2]={},closes[2]={};
    std::vector<rclcpp::Service<Teach>::SharedPtr> services;
    const char* sides[]={"left","right"};
    for(int i=0;i<2;++i)services.push_back(node->create_service<Teach>(std::string("/hardware/teach_gripper/")+sides[i],
      [&,i](Teach::Request::SharedPtr req,Teach::Response::SharedPtr res){
        (req->data?opens[i]:closes[i])++;res->success=accept;res->message=accept?"Accepted; check measured opening":"existing fault";
      }));
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{rclcpp::spin_some(node);if(publish){state["timestamp"]=wallNow();
      std_msgs::msg::String msg;msg.data=QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString();pub->publish(msg);joints->publish(measured(node));}});timer.start(30);
    auto panel=loader_.createSharedInstance("rebot_rviz_controls/TeachingPanel");
    for(int i=0;i<2;++i) {
      const QString side=sides[i];
      auto open=panel->findChild<QPushButton*>("teaching_"+side+"_gripper_open");
      auto close=panel->findChild<QPushButton*>("teaching_"+side+"_gripper_close");
      auto result=panel->findChild<QLabel*>("teaching_"+side+"_gripper_status");
      QVERIFY(open && close && result);
      QTRY_VERIFY_WITH_TIMEOUT(open->isEnabled(),5000);QTest::mouseClick(open,Qt::LeftButton);
      QTRY_COMPARE_WITH_TIMEOUT(opens[i],1,3000);QTRY_VERIFY_WITH_TIMEOUT(close->isEnabled(),3000);
      QTest::mouseClick(close,Qt::LeftButton);QTRY_COMPARE_WITH_TIMEOUT(closes[i],1,3000);
      QTRY_VERIFY_WITH_TIMEOUT(result->text().contains("Accepted"),3000);
      accept=false;QTRY_VERIFY_WITH_TIMEOUT(open->isEnabled(),3000);QTest::mouseClick(open,Qt::LeftButton);
      QTRY_VERIFY_WITH_TIMEOUT(result->text().contains("existing fault"),3000);accept=true;
      state["fault"]="fault";QTRY_VERIFY_WITH_TIMEOUT(!open->isEnabled() && !close->isEnabled(),3000);
      state=hardwareStatus("ACTIVE");QTRY_VERIFY_WITH_TIMEOUT(open->isEnabled(),3000);
      state=hardwareStatus("EXITING");QTRY_VERIFY_WITH_TIMEOUT(!open->isEnabled(),3000);
      state=hardwareStatus("HOLD");QTRY_VERIFY_WITH_TIMEOUT(open->isEnabled(),3000);
      publish=false;QTRY_VERIFY_WITH_TIMEOUT(!open->isEnabled(),3000);publish=true;
    }
    QCOMPARE(opens[0],2);QCOMPARE(opens[1],2);QCOMPARE(closes[0],1);QCOMPARE(closes[1],1);
  }
  void blankPoseNameRequestsAutomaticNameWithoutHardwareCommands() {
    auto node=rclcpp::Node::make_shared("check_auto_pose_panel");
    auto hardware=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
    auto joints=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
    int saves=0,hardware_calls=0;
    auto motion=node->create_service<Teach>("/hardware/teach/both",[&](Teach::Request::SharedPtr,Teach::Response::SharedPtr){++hardware_calls;});
    auto saver=node->create_service<Save>("/teaching/save",[&](Save::Request::SharedPtr req,Save::Response::SharedPtr res){
      ++saves;QCOMPARE(req->parameters.size(),size_t(2));QVERIFY(req->parameters[0].value.string_value.empty());
      rcl_interfaces::msg::SetParametersResult result;result.successful=true;result.reason="pose_00"+std::to_string(saves);res->results.push_back(result);
    });
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{rclcpp::spin_some(node);std_msgs::msg::String message;
      message.data=QJsonDocument(hardwareStatus("ACTIVE")).toJson(QJsonDocument::Compact).toStdString();hardware->publish(message);joints->publish(measured(node));});timer.start(20);
    auto panel=loader_.createSharedInstance("rebot_rviz_controls/TeachingPanel");
    auto save=panel->findChild<QPushButton*>("teaching_save");auto name=panel->findChild<QLineEdit*>("teaching_name");auto status=panel->findChild<QLabel*>("teaching_status");
    QVERIFY(save && name && status);QVERIFY(name->text().isEmpty());
    QTRY_VERIFY_WITH_TIMEOUT(save->isEnabled(),4000);
    QTest::mouseClick(save,Qt::LeftButton);QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("pose_001"),2000);
    QVERIFY(name->text().isEmpty());QTRY_VERIFY_WITH_TIMEOUT(save->isEnabled(),2000);
    QTest::mouseClick(save,Qt::LeftButton);QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("pose_002"),2000);
    QCOMPARE(saves,2);QCOMPARE(hardware_calls,0);
  }
  void startEndWaitForObservedPhases() {
    if(!loader_.isClassAvailable("rebot_rviz_controls/TeachingPanel"))QSKIP("Teaching panel not implemented yet");
    auto node=rclcpp::Node::make_shared("check_teaching_panel_backend");
    auto pub=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
    auto joints=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
    QJsonObject state=hardwareStatus();bool publishing=true,publishing_joints=true,accept=true;int starts[3]={},ends[3]={},saves=0;
    std::vector<rclcpp::Service<Teach>::SharedPtr> services;
    const char* sides[]={"left","right","both"};
    for(int i=0;i<3;++i)services.push_back(node->create_service<Teach>(std::string("/hardware/teach/")+sides[i],
      [&,i](Teach::Request::SharedPtr req,Teach::Response::SharedPtr res){(req->data?starts[i]:ends[i])++;res->success=accept;res->message=accept?"accepted":"owner busy";}));
    auto saver=node->create_service<Save>("/teaching/save",[&](Save::Request::SharedPtr req,Save::Response::SharedPtr res){
      ++saves;QCOMPARE(req->parameters.size(),size_t(2));
      QCOMPARE(req->parameters[0].value.string_value,std::string("sample_pose"));QCOMPARE(req->parameters[1].value.string_value,std::string("right"));
      rcl_interfaces::msg::SetParametersResult result;result.successful=false;result.reason="Database unavailable";res->results.push_back(result);
    });
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{rclcpp::spin_some(node);if(publishing){state["timestamp"]=wallNow();std_msgs::msg::String msg;msg.data=QJsonDocument(state).toJson(QJsonDocument::Compact).toStdString();pub->publish(msg);if(publishing_joints)joints->publish(measured(node));}});timer.start(30);
    auto panel=loader_.createSharedInstance("rebot_rviz_controls/TeachingPanel");
    auto start=panel->findChild<QPushButton*>("teaching_start");auto end=panel->findChild<QPushButton*>("teaching_end");
    auto save=panel->findChild<QPushButton*>("teaching_save");auto arm=panel->findChild<QComboBox*>("teaching_arm");
    auto name=panel->findChild<QLineEdit*>("teaching_name");auto status=panel->findChild<QLabel*>("teaching_status");
    QVERIFY(start && end && save && arm && name && status);
    QVERIFY(!start->isEnabled());QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(),6000);
    QCOMPARE(starts[0]+starts[1]+starts[2]+ends[0]+ends[1]+ends[2]+saves,0);
    arm->setCurrentIndex(arm->findData("right"));name->setText("sample_pose");
    publishing_joints=false;QTest::qWait(400);QVERIFY(!start->isEnabled());QVERIFY(!save->isEnabled());
    publishing_joints=true;QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(),3000);
    state["gravity_ready"]=false;QTest::qWait(150);QVERIFY(!start->isEnabled());QVERIFY(save->isEnabled());
    state["gravity_ready"]=true;state["fault"]="fault test";QTest::qWait(150);QVERIFY(!start->isEnabled());QVERIFY(!save->isEnabled());
    state=hardwareStatus();QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(),3000);
    QTRY_VERIFY_WITH_TIMEOUT(save->isEnabled(),3000);QTest::mouseClick(save,Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("Database unavailable"),3000);QCOMPARE(saves,1);
    QTest::mouseClick(start,Qt::LeftButton);QTest::mouseClick(start,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(starts[1],1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("waiting",Qt::CaseInsensitive),3000);
    QVERIFY(!start->isEnabled());QVERIFY(!save->isEnabled()); // Accepted is not ACTIVE.
    state["teaching"]=QJsonObject{{"left",QJsonObject{{"phase","HOLD"},{"reason",""}}},{"right",QJsonObject{{"phase","ACTIVE"},{"reason",""}}}};
    QTRY_VERIFY_WITH_TIMEOUT(end->isEnabled() && save->isEnabled(),3000);
    QVERIFY(!start->isEnabled());
    auto teach=state["teaching"].toObject();auto right=teach["right"].toObject();
    right["motion"]="FOLLOW";right["lock_ready"]=false;teach["right"]=right;state["teaching"]=teach;
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("ACTIVE / FOLLOW"),3000);
    right["motion"]="LOCKED";teach["right"]=right;state["teaching"]=teach;
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("ACTIVE / LOCKING"),3000);
    QVERIFY(!status->text().contains("ACTIVE / LOCKED"));
    right["lock_ready"]=true;teach["right"]=right;state["teaching"]=teach;
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("ACTIVE / LOCKED"),3000);
    const auto screenshot=qEnvironmentVariable("TEACHING_UI_SCREENSHOT");
    if(!screenshot.isEmpty()){panel->resize(310,400);QVERIFY(panel->grab().save(screenshot));}
    QTest::mouseClick(end,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(ends[1],1,3000);QTest::qWait(100);QVERIFY(!start->isEnabled());
    state=hardwareStatus();QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(),3000);QVERIFY(!end->isEnabled());
    arm->setCurrentIndex(arm->findData("left"));accept=false;QTest::mouseClick(start,Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(status->text().contains("owner busy"),3000);QCOMPARE(starts[0],1);
    arm->setCurrentIndex(arm->findData("both"));accept=true;QTest::mouseClick(start,Qt::LeftButton);
    QTRY_COMPARE_WITH_TIMEOUT(starts[2],1,3000);state=hardwareStatus("ACTIVE");QTRY_VERIFY_WITH_TIMEOUT(end->isEnabled(),3000);
    publishing=false;QTRY_VERIFY_WITH_TIMEOUT(!save->isEnabled() && !start->isEnabled() && !end->isEnabled(),4000);
    QCOMPARE(starts[0]+starts[1]+starts[2],3);QCOMPARE(ends[0]+ends[1]+ends[2],1);
  }
  void observedFaultsOverridePastSuccess() {
    auto node=rclcpp::Node::make_shared("check_teaching_authoritative_status");
    auto status=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
    auto states=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
    QJsonObject health=hardwareStatus();int starts=0,saves=0;
    auto teach=node->create_service<Teach>("/hardware/teach/both",[&](Teach::Request::SharedPtr,Teach::Response::SharedPtr response){
      ++starts;response->success=true;response->message="accepted";
    });
    auto saver=node->create_service<Save>("/teaching/save",[&](Save::Request::SharedPtr,Save::Response::SharedPtr response){
      ++saves;rcl_interfaces::msg::SetParametersResult result;result.successful=true;result.reason="fault_pose";response->results.push_back(result);
    });
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{rclcpp::spin_some(node);health["timestamp"]=wallNow();
      std_msgs::msg::String msg;msg.data=QJsonDocument(health).toJson(QJsonDocument::Compact).toStdString();status->publish(msg);states->publish(measured(node));});timer.start(30);
    auto panel=loader_.createSharedInstance("rebot_rviz_controls/TeachingPanel");
    auto start=panel->findChild<QPushButton*>("teaching_start");auto save=panel->findChild<QPushButton*>("teaching_save");
    auto name=panel->findChild<QLineEdit*>("teaching_name");auto label=panel->findChild<QLabel*>("teaching_status");
    QVERIFY(start && save && name && label);
    QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(),5000);QTest::mouseClick(start,Qt::LeftButton);QTRY_COMPARE_WITH_TIMEOUT(starts,1,3000);
    health=hardwareStatus("ACTIVE");QTRY_VERIFY_WITH_TIMEOUT(label->text().contains("guide"),3000);
    health=hardwareStatus("EXITING");health["fault"]="gravity stale";health["gravity_ready"]=false;
    health["teaching"]=QJsonObject{{"left",QJsonObject{{"phase","EXITING"},{"reason","gravity stale"}}},
                                   {"right",QJsonObject{{"phase","EXITING"},{"reason","gravity stale"}}}};
    QTRY_VERIFY_WITH_TIMEOUT(label->text().contains("EXITING") && label->text().contains("gravity stale"),3000);
    QVERIFY(!label->text().contains("guide"));QVERIFY(!save->isEnabled());
    health=hardwareStatus();health["fault"]="motor fault";
    QTRY_VERIFY_WITH_TIMEOUT(label->text().contains("HOLD") && label->text().contains("motor fault"),3000);
    QVERIFY(!label->text().contains("guide"));QVERIFY(!start->isEnabled());
    health=hardwareStatus("ACTIVE");name->setText("fault_pose");QTRY_VERIFY_WITH_TIMEOUT(save->isEnabled(),3000);QTest::mouseClick(save,Qt::LeftButton);
    QTRY_VERIFY_WITH_TIMEOUT(label->text().contains("Saved:") && label->text().contains("ACTIVE"),3000);
    health=hardwareStatus();QTRY_VERIFY_WITH_TIMEOUT(label->text().contains("Saved:") && label->text().contains("HOLD"),3000);
    QVERIFY(!label->text().contains("guide"));QCOMPARE(starts,1);QCOMPARE(saves,1);
  }
  void lostAcknowledgementDoesNotRetransmit() {
    auto node=rclcpp::Node::make_shared("check_teaching_lost_ack");
    auto status=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
    auto states=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
    int requests=0;QJsonObject health=hardwareStatus();
    auto service=node->create_service<Teach>("/hardware/teach/both",
      [&](std::shared_ptr<rmw_request_id_t>,Teach::Request::SharedPtr){++requests;});
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{rclcpp::spin_some(node);health["timestamp"]=wallNow();
      std_msgs::msg::String msg;msg.data=QJsonDocument(health).toJson(QJsonDocument::Compact).toStdString();status->publish(msg);states->publish(measured(node));});timer.start(30);
    auto panel=loader_.createSharedInstance("rebot_rviz_controls/TeachingPanel");
    auto start=panel->findChild<QPushButton*>("teaching_start");auto end=panel->findChild<QPushButton*>("teaching_end");auto label=panel->findChild<QLabel*>("teaching_status");
    QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(),5000);QTest::mouseClick(start,Qt::LeftButton);QTRY_COMPARE_WITH_TIMEOUT(requests,1,3000);
    QTRY_VERIFY_WITH_TIMEOUT(label->text().contains("acknowledgement lost"),6500);QVERIFY(!start->isEnabled());
    health=hardwareStatus("ACTIVE");QTRY_VERIFY_WITH_TIMEOUT(end->isEnabled(),3000);QVERIFY(!start->isEnabled());QCOMPARE(requests,1);
    health=hardwareStatus();QTRY_VERIFY_WITH_TIMEOUT(start->isEnabled(),3000);QCOMPARE(requests,1);
  }
  void measuredWarehouseRoundTripAndRejections() {
    const QString executable=QCoreApplication::applicationDirPath()+"/teaching_store";
    QVERIFY2(QFileInfo::exists(executable),"Teaching store executable missing");
    QTemporaryDir directory;QVERIFY(directory.isValid());
    const auto path=directory.path()+"/states.sqlite3";
    QProcess process;
    process.start(executable,{"--ros-args","-p","robot_description:="+QString::fromStdString(robotDescription()),
      "-p","robot_description_semantic:=<robot name='teaching_test'/>","-p","warehouse_plugin:=warehouse_ros_sqlite::DatabaseConnection","-p","warehouse_host:="+path,"-p","warehouse_port:=0"});
    QVERIFY(process.waitForStarted());
    auto node=rclcpp::Node::make_shared("check_teaching_store_client",rclcpp::NodeOptions().parameter_overrides({
      rclcpp::Parameter("warehouse_port",0),rclcpp::Parameter("warehouse_plugin","warehouse_ros_sqlite::DatabaseConnection"),rclcpp::Parameter("warehouse_host",path.toStdString())}).automatically_declare_parameters_from_overrides(true));
    auto states=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
    auto targets=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/accepted_targets",1);
    auto status=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
    auto client=node->create_client<Save>("/teaching/save");
    QJsonObject health=hardwareStatus();sensor_msgs::msg::JointState sample=measured(node);bool fresh=true,publish=true,fresh_status=true;
    QTimer timer;connect(&timer,&QTimer::timeout,[&]{rclcpp::spin_some(node);if(!publish)return;
      if(fresh_status)health["timestamp"]=wallNow();std_msgs::msg::String message;message.data=QJsonDocument(health).toJson(QJsonDocument::Compact).toStdString();status->publish(message);
      if(fresh)sample.header.stamp=node->now();states->publish(sample);
      auto commanded=measured(node);for(auto& q:commanded.position)q=9.;targets->publish(commanded);
    });timer.start(20);
    QTRY_VERIFY_WITH_TIMEOUT(client->service_is_ready(),10000);QTest::qWait(250);
    auto call=[&](std::string name,std::string arm="both") {
      auto request=std::make_shared<Save::Request>();request->parameters={rclcpp::Parameter("state_name",name).to_parameter_msg(),rclcpp::Parameter("arm",arm).to_parameter_msg()};
      auto future=client->async_send_request(request);
      const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(5);
      while(future.wait_for(std::chrono::milliseconds(0))!=std::future_status::ready && std::chrono::steady_clock::now()<deadline)QTest::qWait(20);
      if(future.wait_for(std::chrono::milliseconds(0))!=std::future_status::ready)throw std::runtime_error("Save response timeout: "+process.readAllStandardError().toStdString());
      auto response=future.get();if(response->results.size()!=1)throw std::runtime_error("Expected one atomic save result");return response->results.front();
    };
    auto saved=call("measured_hold","left");QVERIFY2(saved.successful,saved.reason.c_str());
    warehouse_ros::DatabaseLoader loader(node);auto db=loader.loadDatabase();db->setParams(path.toStdString(),0);QVERIFY(db->connect());
    moveit_warehouse::RobotStateStorage storage(db);moveit_warehouse::RobotStateWithMetadata loaded;
    QVERIFY(storage.getRobotState(loaded,"measured_hold","teaching_test"));
    QCOMPARE(loaded->joint_state.name.size(),size_t(16));
    std::map<std::string,double> values;for(size_t i=0;i<loaded->joint_state.name.size();++i)values[loaded->joint_state.name[i]]=loaded->joint_state.position[i];
    QCOMPARE(values["left_joint3"],.3);QVERIFY(std::abs(values["right_joint6"]+.6)<1e-12);
    QCOMPARE(values["left_gripper_joint1"],-.023);QCOMPARE(values["left_gripper_joint2"],.024);
    QCOMPARE(values["right_gripper_joint1"],.031);QCOMPARE(values["right_gripper_joint2"],-.032);QVERIFY(!loaded->is_diff);
    auto records=db->openCollectionPtr<std_msgs::msg::String>(moveit_warehouse::RobotStateStorage::DATABASE_NAME,"teaching_snapshots");
    auto query=records->createQuery();query->append("state_name","measured_hold");auto record=records->findOne(query);
    auto metadata=QJsonDocument::fromJson(QByteArray::fromStdString(record->data)).object();
    QCOMPARE(metadata["source"].toString(),QString("/hardware/joint_states"));QCOMPARE(metadata["arm"].toString(),QString("left"));
    QCOMPARE(metadata["model_sha256"].toString().size(),64);QVERIFY(metadata["measured_timestamp"].toDouble()>wallNow()-5.);
    auto first_auto=call("");QVERIFY2(first_auto.successful,first_auto.reason.c_str());QVERIFY(first_auto.reason.rfind("pose_001",0)==0);
    auto second_auto=call("");QVERIFY(second_auto.successful);QVERIFY(second_auto.reason.rfind("pose_002",0)==0);
    QVERIFY(call("pose_009").successful);
    auto next_auto=call("");QVERIFY(next_auto.successful);QVERIFY(next_auto.reason.rfind("pose_010",0)==0);
    QVERIFY(storage.getRobotState(loaded,"pose_010","teaching_test"));QCOMPARE(loaded->joint_state.position,measured(node).position);
    QVERIFY(!call("measured_hold").successful);QVERIFY(storage.getRobotState(loaded,"measured_hold","teaching_test"));QCOMPARE(loaded->joint_state.position,measured(node).position);
    fresh_status=false;health["timestamp"]=wallNow()-10.;QTest::qWait(80);QVERIFY(!call("status_stale").successful);
    health["timestamp"]=wallNow()+10.;QTest::qWait(80);QVERIFY(!call("status_future").successful);
    fresh_status=true;health.remove("enabled");QTest::qWait(80);QVERIFY(!call("status_malformed").successful);
    health=hardwareStatus();fresh=false;sample.header.stamp=rclcpp::Time(node->now().nanoseconds()-2000000000LL);QTest::qWait(80);QVERIFY(!call("stale").successful);
    sample.header.stamp=rclcpp::Time(node->now().nanoseconds()+10000000000LL);QTest::qWait(80);QVERIFY(!call("future").successful);
    fresh=true;sample=measured(node);sample.name.pop_back();sample.position.pop_back();QTest::qWait(80);QVERIFY(!call("partial").successful);
    sample=measured(node);sample.position[3]=std::numeric_limits<double>::quiet_NaN();QTest::qWait(80);QVERIFY(!call("nan").successful);
    sample=measured(node);sample.name[1]=sample.name[0];QTest::qWait(80);QVERIFY(!call("duplicate_joint").successful);
    sample=measured(node);sample.position.pop_back();QTest::qWait(80);QVERIFY(!call("length_mismatch").successful);
    sample=measured(node);health["enabled"]=false;QTest::qWait(80);QVERIFY(!call("disabled").successful);
    health=hardwareStatus();health["fault"]="fault test";QTest::qWait(80);QVERIFY(!call("fault").successful);
    health=hardwareStatus();health["released_sides"]=QJsonArray{"right"};QTest::qWait(80);QVERIFY(!call("released").successful);
    health=hardwareStatus("ENTERING");QTest::qWait(80);QVERIFY(!call("transition").successful);
    health=hardwareStatus("ACTIVE");QTest::qWait(80);QVERIFY(call("measured_active").successful);
    QVERIFY(!call("../bad_name").successful);
    auto parameters=node->create_client<Save>("/rebot_teaching_store/set_parameters");QTRY_VERIFY_WITH_TIMEOUT(parameters->service_is_ready(),3000);
    auto request=std::make_shared<Save::Request>();request->parameters={rclcpp::Parameter("warehouse_host","/proc/rebot-teaching-forbidden.sqlite3").to_parameter_msg()};
    auto changed=parameters->async_send_request(request);
    QTRY_VERIFY_WITH_TIMEOUT(changed.wait_for(std::chrono::milliseconds(0))==std::future_status::ready,3000);
    QVERIFY(changed.get()->results.front().successful);auto failed=call("db_failure");QVERIFY(!failed.successful);
    QVERIFY(QString::fromStdString(failed.reason).contains("database",Qt::CaseInsensitive) || QString::fromStdString(failed.reason).contains("open",Qt::CaseInsensitive));
    request=std::make_shared<Save::Request>();request->parameters={rclcpp::Parameter("warehouse_host",path.toStdString()).to_parameter_msg()};
    changed=parameters->async_send_request(request);QTRY_VERIFY_WITH_TIMEOUT(changed.wait_for(std::chrono::milliseconds(0))==std::future_status::ready,3000);
    QVERIFY(changed.get()->results.front().successful);QVERIFY(!call("wrong_arm","other").successful);
    publish=false;QTest::qWait(2200);QVERIFY(!call("receipt_stale").successful);
    std::vector<std::string> names;storage.getKnownRobotStates(names,"teaching_test");QCOMPARE(names.size(),size_t(6));
    const auto arguments=process.arguments();process.terminate();QVERIFY(process.waitForFinished(5000));
    QTRY_VERIFY_WITH_TIMEOUT(!client->service_is_ready(),5000);
    publish=true;process.start(executable,arguments);QVERIFY(process.waitForStarted());
    QTRY_VERIFY_WITH_TIMEOUT(client->service_is_ready(),6000);QTest::qWait(150);
    auto restarted=call("");QVERIFY2(restarted.successful,restarted.reason.c_str());QVERIFY(restarted.reason.rfind("pose_011",0)==0);
    process.terminate();QVERIFY(process.waitForFinished(5000));
  }
};
int main(int argc,char** argv) {
  if(!std::getenv("ROS_DOMAIN_ID") || std::string(std::getenv("ROS_DOMAIN_ID"))!="179")return 2;
  rclcpp::init(argc,argv);QApplication app(argc,argv);CheckTeaching test;int result=QTest::qExec(&test,argc,argv);rclcpp::shutdown();return result;
}
#include "check_teaching.moc"
