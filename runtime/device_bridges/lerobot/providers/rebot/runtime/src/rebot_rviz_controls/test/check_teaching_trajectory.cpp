#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/srv/set_parameters.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <std_msgs/msg/string.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <QApplication>
#include <QTest>
#include <QTimer>
#include <QProcess>
#include <QTemporaryDir>
#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QJsonArray>
#include <QJsonObject>
#include <QCryptographicHash>
#include <QDateTime>
#include <limits>

using Command=rcl_interfaces::srv::SetParameters;
static double wallNow(){return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();}
static std::string urdf(const std::string& seed="0.123"){
  std::string xml="<robot name='trajectory_test'><link name='base'/>";
  for(const std::string side:{"left","right"}){
    std::string parent="base";
    for(int i=1;i<=8;++i){const auto name=side+(i<=6?"_joint"+std::to_string(i):"_gripper_joint"+std::to_string(i-6));
      xml+="<link name='"+name+"_link'/><joint name='"+name+"' type='"+(i<=6?"revolute":"prismatic")+"'><parent link='"+parent+"'/><child link='"+name+"_link'/><axis xyz='0 0 1'/><limit lower='-10' upper='10' effort='10' velocity='1'/></joint>";parent=name+"_link";}
  }return xml+"<ros2_control name='mock' type='system'><joint name='left_joint1'><state_interface name='position'><param name='initial_value'>"+seed+"</param></state_interface></joint></ros2_control></robot>";
}
struct Fixture {
  QTemporaryDir dir;
  QProcess process;
  rclcpp::Node::SharedPtr node=rclcpp::Node::make_shared("check_trajectory_client");
  rclcpp::Publisher<sensor_msgs::msg::JointState>::SharedPtr measured=node->create_publisher<sensor_msgs::msg::JointState>("/hardware/joint_states",1);
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr hardware=node->create_publisher<std_msgs::msg::String>("/hardware/output_status",1);
  rclcpp::Client<Command>::SharedPtr client=node->create_client<Command>("/teaching/trajectory");
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr status_sub;
  QJsonObject status,health;
  sensor_msgs::msg::JointState sample;
  bool publish_joints=true,publish_status=true,fresh=true;
  QTimer timer;
  explicit Fixture(const QString& directory={}){
    QJsonObject side{{"phase","ACTIVE"},{"reason",""},{"motion","FOLLOW"},{"lock_ready",false}};
    health={{"timestamp",wallNow()},{"enabled",true},{"fault",""},{"released_sides",QJsonArray{}},{"gravity_ready",false},
      {"tracking",QJsonObject{{"left",true},{"right",true}}},{"teaching",QJsonObject{{"left",side},{"right",side}}}};
    for(const std::string arm:{"left","right"}){
      for(int i=1;i<=6;++i){sample.name.push_back(arm+"_joint"+std::to_string(i));sample.position.push_back((arm=="left"?1.:-1.)*i*.1);}
      sample.name.push_back(arm+"_gripper_joint1");sample.position.push_back(arm=="left"?-.023:.031);
      sample.name.push_back(arm+"_gripper_joint2");sample.position.push_back(arm=="left"?.024:-.032);
    }
    status_sub=node->create_subscription<std_msgs::msg::String>("/teaching/trajectory/status",rclcpp::QoS(1).transient_local(),[this](std_msgs::msg::String::ConstSharedPtr msg){status=QJsonDocument::fromJson(QByteArray::fromStdString(msg->data)).object();});
    QObject::connect(&timer,&QTimer::timeout,[this]{rclcpp::spin_some(node);
      if(publish_status){health["timestamp"]=wallNow();std_msgs::msg::String msg;msg.data=QJsonDocument(health).toJson(QJsonDocument::Compact).toStdString();hardware->publish(msg);}
      if(publish_joints){if(fresh)sample.header.stamp=node->now();measured->publish(sample);}});timer.start(5);
    process.start(QCoreApplication::applicationDirPath()+"/teaching_trajectory",{"--ros-args","-p","robot_description:="+QString::fromStdString(urdf()),"-p","robot_description_semantic:=<robot name='trajectory_test'/>","-p","teaching_trajectory_directory:="+(directory.isEmpty()?dir.path():directory)});
  }
  ~Fixture(){timer.stop();process.terminate();if(!process.waitForFinished(3000)){process.kill();process.waitForFinished(1000);}}
  rcl_interfaces::msg::SetParametersResult command(const std::string& action,const std::string& name="",const std::string& arm="both"){
    auto request=std::make_shared<Command::Request>();request->parameters={rclcpp::Parameter("action",action).to_parameter_msg()};
    if(action=="start"){request->parameters.push_back(rclcpp::Parameter("name",name).to_parameter_msg());request->parameters.push_back(rclcpp::Parameter("arm",arm).to_parameter_msg());}
    auto result=client->async_send_request(request);const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(3);
    while(result.wait_for(std::chrono::milliseconds(0))!=std::future_status::ready && std::chrono::steady_clock::now()<deadline)QTest::qWait(10);
    if(result.wait_for(std::chrono::milliseconds(0))!=std::future_status::ready)throw std::runtime_error("Recorder response timeout: "+process.readAllStandardError().toStdString());
    auto response=result.get();if(response->results.size()!=1)throw std::runtime_error("Expected one atomic result");return response->results.front();
  }
  QStringList files() const {return QDir(dir.path()).entryList({"*.json"},QDir::Files);}
};
class CheckTrajectory:public QObject {
  Q_OBJECT
private Q_SLOTS:
  void executableAvailable(){QVERIFY2(QFile::exists(QCoreApplication::applicationDirPath()+"/teaching_trajectory"),"Observer recorder executable missing");}
  void liveRecorderIsExclusiveButKilledRecorderReleasesLock(){
    QTemporaryDir shared;
    QString previous;
    {
      Fixture f(shared.path());
      QVERIFY(f.process.waitForStarted());
      QTRY_VERIFY_WITH_TIMEOUT(!f.status["instance_id"].toString().isEmpty(),6000);
      previous=f.status["instance_id"].toString();
      QProcess other;
      other.start(f.process.program(),f.process.arguments());
      QVERIFY(other.waitForFinished(6000));
      QVERIFY(other.exitCode()!=0);
      QVERIFY(other.readAllStandardError().contains("Another trajectory recorder"));
      f.process.kill();
      QVERIFY(f.process.waitForFinished(3000));
    }
    Fixture f(shared.path());
    QVERIFY(f.process.waitForStarted());
    QTRY_VERIFY_WITH_TIMEOUT(!f.status["instance_id"].toString().isEmpty() &&
                            f.status["instance_id"].toString()!=previous,6000);
    QTRY_VERIFY_WITH_TIMEOUT(f.client->service_is_ready(),6000);
    QTest::qWait(200);
    QCOMPARE(f.process.state(),QProcess::Running);
    QVERIFY(f.command("start","restarted","left").successful);
  }
  void signedMeasuredGrippersAndTimingAreSavedAtomically(){
    Fixture f;QVERIFY(f.process.waitForStarted());QTRY_VERIFY_WITH_TIMEOUT(f.client->service_is_ready(),6000);QTest::qWait(150);
    auto result=f.command("start","손으로 기록","left");QVERIFY2(result.successful,result.reason.c_str());
    QTRY_VERIFY_WITH_TIMEOUT(f.status["recording"].toBool(),2000);QVERIFY(f.files().empty());
    const auto id=f.status["id"].toString();QVERIFY(!id.isEmpty() && !id.contains('/'));
    QVERIFY(!f.command("start","overlap").successful);
    QTest::qWait(160);f.sample.position[6]=-.041;f.sample.position[7]=.042;QTest::qWait(160);
    QVERIFY(f.command("stop").successful);QTRY_VERIFY_WITH_TIMEOUT(!f.status["recording"].toBool(),2000);QCOMPARE(f.files(),QStringList{id+".json"});
    QFile file(f.dir.path()+"/"+id+".json");QVERIFY(file.open(QIODevice::ReadOnly));const auto data=QJsonDocument::fromJson(file.readAll()).object();
    QCOMPARE(data["schema_version"].toInt(),1);QCOMPARE(data["name"].toString(),QString("손으로 기록"));QCOMPARE(data["arm"].toString(),QString("left"));
    QCOMPARE(data["source"].toString(),QString("/hardware/joint_states"));QCOMPARE(data["units"].toString(),QString("ros_joint"));QCOMPARE(data["robot"].toString(),QString("trajectory_test"));
    QCOMPARE(data["joint_units"].toArray(),QJsonArray({"rad","rad","rad","rad","rad","rad","m","m"}));
    QVERIFY(QDateTime::fromString(data["created_at"].toString(),Qt::ISODateWithMs).isValid());
    QByteArray fingerprint=QByteArray::fromStdString(urdf(""));fingerprint.append('\0');fingerprint.append("<robot name='trajectory_test'/>");
    QCOMPARE(data["model_sha256"].toString(),QString(QCryptographicHash::hash(fingerprint,QCryptographicHash::Sha256).toHex()));
    QCOMPARE(data["joint_names"].toArray(),QJsonArray({"left_joint1","left_joint2","left_joint3","left_joint4","left_joint5","left_joint6","left_gripper_joint1","left_gripper_joint2"}));
    const auto points=data["points"].toArray();QVERIFY(points.size()>3);QCOMPARE(points.first().toObject()["time_from_start_s"].toDouble(),0.);
    QCOMPARE(points.first().toObject()["positions"].toArray()[6].toDouble(),-.023);QCOMPARE(points.first().toObject()["positions"].toArray()[7].toDouble(),.024);
    QCOMPARE(points.last().toObject()["positions"].toArray()[6].toDouble(),-.041);QCOMPARE(points.last().toObject()["positions"].toArray()[7].toDouble(),.042);
    double previous=-1.;for(int i=0;i<points.size();++i){auto point=points[i].toObject();const double time=point["time_from_start_s"].toDouble();QVERIFY(time>previous);if(previous>=0. && i<points.size()-1)QVERIFY(time-previous>=.019999999);previous=time;QCOMPARE(point["positions"].toArray().size(),8);}
    QVERIFY(!f.command("start","손으로 기록").successful);QVERIFY(!f.command("stop").successful);
    auto status_client=f.node->create_client<std_srvs::srv::Trigger>("/teaching/trajectory/status");QTRY_VERIFY_WITH_TIMEOUT(status_client->service_is_ready(),2000);
    auto snapshot=status_client->async_send_request(std::make_shared<std_srvs::srv::Trigger::Request>());
    QTRY_VERIFY_WITH_TIMEOUT(snapshot.wait_for(std::chrono::milliseconds(0))==std::future_status::ready,2000);
    auto response=snapshot.get();QVERIFY(response->success);auto current=QJsonDocument::fromJson(QByteArray::fromStdString(response->message)).object();
    QCOMPARE(current["id"].toString(),id);QCOMPARE(current["outcome"].toString(),QString("saved"));QVERIFY(!current["recording"].toBool());
    QTRY_VERIFY_WITH_TIMEOUT(!f.node->get_node_names().empty(),2000);
    QCOMPARE(f.node->get_node_graph_interface()->get_client_names_and_types_by_node("rebot_teaching_trajectory","/").size(),size_t(0));
    for(const auto& [topic,types]:f.node->get_topic_names_and_types())for(const auto& info:f.node->get_publishers_info_by_topic(topic))
      if(info.node_name()=="rebot_teaching_trajectory")QVERIFY2(topic=="/teaching/trajectory/status" || topic=="/rosout" || topic=="/parameter_events",topic.c_str());
  }
  void bothArmsSpanMultipleChunksAndTheNextTakeStartsEmpty(){
    Fixture f;QVERIFY(f.process.waitForStarted());QTRY_VERIFY_WITH_TIMEOUT(f.client->service_is_ready(),6000);
    for(auto& value:f.sample.position)value+=.012345678901234;
    QTest::qWait(150);
    const auto start=f.command("start","multi-chunk take");
    QVERIFY2(start.successful,start.reason.c_str());
    QTRY_VERIFY_WITH_TIMEOUT(f.status["samples"].toInt()>=230,12000);
    QVERIFY(f.files().empty());
    const auto result=f.command("stop");
    QVERIFY2(result.successful,result.reason.c_str());
    QFile file(f.dir.filePath(f.files().first()));
    QVERIFY(file.open(QIODevice::ReadOnly));QVERIFY(file.size()>65536);
    const auto data=QJsonDocument::fromJson(file.readAll()).object();
    QCOMPARE(data["name"].toString(),QString("multi-chunk take"));
    const auto points=data["points"].toArray();
    QCOMPARE(points.size(),QJsonDocument::fromJson(QByteArray::fromStdString(result.reason)).object()["samples"].toInt());
    for(const auto& point:points)QCOMPARE(point.toObject()["positions"].toArray().size(),16);
    const auto next=f.command("start","next","right");
    QVERIFY(next.successful);
    QCOMPARE(QJsonDocument::fromJson(QByteArray::fromStdString(next.reason)).object()["samples"].toInt(),1);
    QVERIFY(f.command("cancel").successful);
  }
  void finalFreshEndpointIsKeptBelowPeriodicInterval(){
    Fixture f;QVERIFY(f.process.waitForStarted());QTRY_VERIFY_WITH_TIMEOUT(f.client->service_is_ready(),6000);QTest::qWait(150);
    QVERIFY(f.command("start","exact endpoint","right").successful);f.publish_joints=false;QTest::qWait(60);
    f.sample.header.stamp=f.node->now();f.sample.position[14]=.075;f.sample.position[15]=-.076;f.measured->publish(f.sample);QTest::qWait(30);
    const auto previous_stamp=rclcpp::Time(f.sample.header.stamp).nanoseconds();
    f.sample.header.stamp=rclcpp::Time(previous_stamp+1);f.sample.position[14]=.081;f.sample.position[15]=-.082;f.measured->publish(f.sample);QTest::qWait(15);
    QVERIFY(f.command("stop").successful);QCOMPARE(f.files().size(),1);
    QFile file(f.dir.path()+"/"+f.files().front());QVERIFY(file.open(QIODevice::ReadOnly));auto data=QJsonDocument::fromJson(file.readAll()).object();const auto points=data["points"].toArray();
    QVERIFY(points.size()>=3);QCOMPARE(data["joint_names"].toArray()[0].toString(),QString("right_joint1"));
    QCOMPARE(points.last().toObject()["positions"].toArray()[6].toDouble(),.081);QCOMPARE(points.last().toObject()["positions"].toArray()[7].toDouble(),-.082);
    const auto gap=points.last().toObject()["time_from_start_s"].toDouble()-points[points.size()-2].toObject()["time_from_start_s"].toDouble();QVERIFY(gap>0. && gap<1e-8);
  }
  void staleFaultPartialAndCancelNeverPublishIncompleteFiles(){
    Fixture f;QVERIFY(f.process.waitForStarted());QTRY_VERIFY_WITH_TIMEOUT(f.client->service_is_ready(),6000);QTest::qWait(150);
    auto begin=[&](const std::string& name){auto result=f.command("start",name);if(!result.successful)throw std::runtime_error(result.reason);
      const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(2);
      while((!f.status["recording"].toBool() || f.status["name"].toString().toStdString()!=name) && std::chrono::steady_clock::now()<deadline)QTest::qWait(10);
      if(!f.status["recording"].toBool())throw std::runtime_error("No active recording status");};
    begin("stale");f.publish_joints=false;QTRY_VERIFY_WITH_TIMEOUT(!f.status["recording"].toBool(),2000);QVERIFY(f.files().empty());QVERIFY(!f.command("stop").successful);
    f.publish_joints=true;QTest::qWait(100);begin("fault");f.health["fault"]="motor fault";QTRY_VERIFY_WITH_TIMEOUT(!f.status["recording"].toBool(),2000);QVERIFY(f.files().empty());
    f.health["fault"]="";QTest::qWait(100);begin("partial");f.sample.name.pop_back();f.sample.position.pop_back();QTRY_VERIFY_WITH_TIMEOUT(!f.status["recording"].toBool(),2000);QVERIFY(f.files().empty());
    f.sample.name.push_back("right_gripper_joint2");f.sample.position.push_back(-.032);QTest::qWait(100);begin("cancel");QTest::qWait(80);QVERIFY(f.command("cancel").successful);QTRY_VERIFY_WITH_TIMEOUT(!f.status["recording"].toBool(),2000);QVERIFY(f.files().empty());
    begin("disconnect");f.publish_status=false;QTRY_VERIFY_WITH_TIMEOUT(!f.status["recording"].toBool(),3000);QVERIFY(f.files().empty());
    f.publish_status=true;QTest::qWait(100);f.sample.position[6]=std::numeric_limits<double>::quiet_NaN();QTest::qWait(80);QVERIFY(!f.command("start","nan").successful);QVERIFY(f.files().empty());
  }
};
int main(int argc,char** argv){if(!std::getenv("ROS_DOMAIN_ID") || std::string(std::getenv("ROS_DOMAIN_ID"))!="179")return 2;rclcpp::init(argc,argv);QApplication app(argc,argv);CheckTrajectory test;const int result=QTest::qExec(&test,argc,argv);rclcpp::shutdown();return result;}
#include "check_teaching_trajectory.moc"
