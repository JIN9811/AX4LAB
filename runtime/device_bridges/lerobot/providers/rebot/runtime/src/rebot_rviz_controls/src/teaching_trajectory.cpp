// Measured-feedback observer only: no hardware, teaching, planning or motion clients.
#include "rebot_rviz_controls/teaching_status.hpp"
#include "rebot_rviz_controls/model_fingerprint.hpp"
#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/srv/set_parameters.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <std_msgs/msg/string.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <QCryptographicHash>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <sys/file.h>
#include <QSaveFile>
#include <QUuid>
#include <map>
#include <memory>
#include <algorithm>
#include <vector>

namespace rebot_rviz_controls {
class TeachingTrajectory {
  using Command=rcl_interfaces::srv::SetParameters;
  static constexpr int max_samples=180001;
  static constexpr double max_duration=3600.;
  static constexpr qint64 max_bytes=64LL*1024*1024;
  rclcpp::Node::SharedPtr node_;
  robot_model_loader::RobotModelLoader loader_;
  moveit::core::RobotModelConstPtr model_;
  TeachingStatus hardware_;
  sensor_msgs::msg::JointState measured_;
  std::chrono::steady_clock::time_point received_{},last_capture_{};
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr measured_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr hardware_sub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr status_pub_;
  rclcpp::Service<Command>::SharedPtr command_service_;
  rclcpp::Service<std_srvs::srv::Trigger>::SharedPtr status_service_;
  rclcpp::TimerBase::SharedPtr watchdog_;
  QDir directory_;
  QFile recorder_lock_;
  QString fingerprint_,instance_=QUuid::createUuid().toString(QUuid::WithoutBraces);
  QString id_,name_,arm_,created_at_,outcome_="idle",message_="Ready";
  QStringList joints_,joint_units_;
  // Reuse the exact bytes counted at capture. Bounded chunks avoid copying
  // the entire trajectory as it grows or serializing it again on Stop.
  static constexpr int chunk_bytes = 64 * 1024;
  std::vector<QByteArray> chunks_;
  bool recording_=false;
  int samples_=0,revision_=0;
  int64_t first_stamp_=0,last_stamp_=0;
  qint64 point_bytes_=0;
  double duration_=0.;
public:
  explicit TeachingTrajectory(const rclcpp::Node::SharedPtr& node):node_(node),loader_(node,"robot_description",false),model_(loader_.getModel()) {
    if(!model_)throw std::runtime_error("Trajectory recording requires the complete robot model");
    if(!node_->has_parameter("teaching_trajectory_directory"))node_->declare_parameter("teaching_trajectory_directory","/workspace/.runtime/teaching-trajectories");
    directory_=QDir(QString::fromStdString(node_->get_parameter("teaching_trajectory_directory").as_string()));
    if(!directory_.isAbsolute() || !directory_.mkpath("."))throw std::runtime_error("Cannot open absolute teaching trajectory directory");
    // Container PIDs are reused on restart. A kernel lock dies with its
    // file descriptor even after SIGKILL, unlike a PID lock file.
    recorder_lock_.setFileName(directory_.filePath(".recorder.lock"));
    if(!recorder_lock_.open(QIODevice::ReadWrite))
      throw std::runtime_error("Cannot open trajectory recorder lock");
    if(::flock(recorder_lock_.handle(), LOCK_EX | LOCK_NB) != 0)
      throw std::runtime_error("Another trajectory recorder owns this directory");
    QCryptographicHash hash(QCryptographicHash::Sha256);
    hash.addData(QByteArray::fromStdString(rebot_model_fingerprint::stable_urdf(node_->get_parameter("robot_description").as_string())));hash.addData(QByteArray(1,'\0'));
    hash.addData(QByteArray::fromStdString(node_->get_parameter("robot_description_semantic").as_string()));fingerprint_=hash.result().toHex();
    status_pub_=node_->create_publisher<std_msgs::msg::String>("/teaching/trajectory/status",rclcpp::QoS(1).transient_local());
    measured_sub_=node_->create_subscription<sensor_msgs::msg::JointState>("/hardware/joint_states",rclcpp::SensorDataQoS(),[this](sensor_msgs::msg::JointState::ConstSharedPtr msg){
      measured_=*msg;received_=std::chrono::steady_clock::now();
      if(recording_)try{capture(false);}catch(const std::exception& e){abort(e.what());}
    });
    hardware_sub_=node_->create_subscription<std_msgs::msg::String>("/hardware/output_status",1,[this](std_msgs::msg::String::ConstSharedPtr msg){
      hardware_.update(msg->data);if(recording_)try{checkHealth();}catch(const std::exception& e){abort(e.what());}
    });
    command_service_=node_->create_service<Command>("/teaching/trajectory",[this](Command::Request::SharedPtr request,Command::Response::SharedPtr response){
      rcl_interfaces::msg::SetParametersResult result;
      try{command(*request);result.successful=true;result.reason=statusJson();}
      catch(const std::exception& e){result.reason=e.what();RCLCPP_WARN(node_->get_logger(),"Trajectory request rejected: %s",e.what());}
      response->results.push_back(result);publish();
    });
    status_service_=node_->create_service<std_srvs::srv::Trigger>("/teaching/trajectory/status",[this](std_srvs::srv::Trigger::Request::SharedPtr,std_srvs::srv::Trigger::Response::SharedPtr response){
      inspect();response->success=true;response->message=statusJson();
    });
    watchdog_=node_->create_wall_timer(std::chrono::milliseconds(100),[this]{inspect();publish();});publish();
  }
private:
  QJsonObject status() const {
    return {{"recording",recording_},{"id",id_},{"name",name_},{"arm",arm_},{"samples",samples_},{"duration_s",duration_},
      {"message",message_},{"outcome",outcome_},{"timestamp",teachingWallTime()},{"instance_id",instance_},{"revision",revision_}};
  }
  std::string statusJson() const{return QJsonDocument(status()).toJson(QJsonDocument::Compact).toStdString();}
  void publish(){std_msgs::msg::String msg;msg.data=statusJson();status_pub_->publish(msg);}
  void checkHealth() const {
    if(!hardware_.fresh())throw std::runtime_error("Hardware status missing, malformed or stale; recording discarded");
    if(!hardware_.healthy(arm_) || (hardware_.state.contains("connected") && !hardware_.state["connected"].toBool()))
      throw std::runtime_error("Selected arm disabled, disconnected, released or faulted; recording discarded");
  }
  QJsonArray measuredPositions() const {
    const double age=node_->now().seconds()-rclcpp::Time(measured_.header.stamp).seconds();
    if(!std::isfinite(age) || age<0. || age>.25 || std::chrono::steady_clock::now()-received_>std::chrono::milliseconds(250))
      throw std::runtime_error("Measured joint feedback missing, stale or future dated; recording discarded");
    if(measured_.name.size()!=measured_.position.size())throw std::runtime_error("Malformed measured joint feedback; recording discarded");
    std::map<std::string,double> values;
    for(size_t i=0;i<measured_.name.size();++i)
      if(!std::isfinite(measured_.position[i]) || !values.emplace(measured_.name[i],measured_.position[i]).second)
        throw std::runtime_error("Duplicate or nonfinite measured joint; recording discarded");
    QJsonArray result;
    for(const auto& joint:joints_){const auto value=values.find(joint.toStdString());
      if(value==values.end())throw std::runtime_error("Incomplete measured feedback; missing "+joint.toStdString()+"; recording discarded");
      result.append(value->second); // Never normalize, mirror or clamp signed encoder values.
    }return result;
  }
  void inspect(){if(recording_)try{checkHealth();measuredPositions();}catch(const std::exception& e){abort(e.what());}}
  void abort(const QString& why){recording_=false;outcome_="discarded";message_=why;chunks_.clear();++revision_;publish();}
  static QByteArray encodePoint(double time,const QJsonArray& positions) {
    return QJsonDocument(QJsonObject{{"time_from_start_s",time},{"positions",positions}}).toJson(QJsonDocument::Compact);
  }
  void appendPoint(const QByteArray& point) {
    if(chunks_.empty() || chunks_.back().size()+point.size()+1>chunk_bytes) {
      chunks_.emplace_back();
      chunks_.back().reserve(chunk_bytes);
    }
    if(samples_>0) {chunks_.back().append(',');++point_bytes_;}
    chunks_.back().append(point);point_bytes_+=point.size();++samples_;
  }
  void capture(bool final) {
    checkHealth();const auto positions=measuredPositions();const auto stamp=rclcpp::Time(measured_.header.stamp).nanoseconds();
    if(stamp<last_stamp_)throw std::runtime_error("Measured timestamps moved backwards; recording discarded");
    if(stamp==last_stamp_)return;
    const double time=static_cast<double>(stamp-first_stamp_)/1e9;
    if(time>max_duration){finish("Saved — one-hour recording limit reached");return;}
    if(!final && (stamp-last_stamp_<20000000LL || std::chrono::steady_clock::now()-last_capture_<std::chrono::milliseconds(20)))return;
    const auto point=encodePoint(time,positions);
    const auto bytes=point.size()+1;
    // Leave room for the fixed metadata so the last valid complete take is
    // saved before the shared reader's byte limit can be exceeded.
    if(point_bytes_+bytes>max_bytes-4096){finish("Saved — recording file-size limit reached");return;}
    appendPoint(point);
    last_stamp_=stamp;last_capture_=std::chrono::steady_clock::now();duration_=time;
    if(samples_>=max_samples || time>=max_duration)finish("Saved — recording limit reached");
  }
  void ensureUnique(const QString& name) const {
    for(const auto& file:directory_.entryList({"*.json"},QDir::Files)){
      QFile existing(directory_.filePath(file));
      if(!existing.open(QIODevice::ReadOnly) || existing.size()>max_bytes)throw std::runtime_error("Cannot verify unique trajectory names; inspect trajectory directory");
      QJsonParseError error;const auto data=QJsonDocument::fromJson(existing.readAll(),&error);
      if(error.error!=QJsonParseError::NoError || !data.isObject() || !data.object()["name"].isString())
        throw std::runtime_error("Cannot verify unique trajectory names; malformed trajectory file");
      if(data.object()["name"].toString()==name)throw std::runtime_error("Name already exists; choose a new trajectory name");
    }
  }
  void finish(const QString& reason) {
    if(samples_<2)throw std::runtime_error("Recording too short; at least two measured samples required");
    ensureUnique(name_);
    const QJsonObject data{{"schema_version",1},{"id",id_},{"name",name_},{"arm",arm_},{"robot",QString::fromStdString(model_->getName())},
      {"model_sha256",fingerprint_},{"source","/hardware/joint_states"},{"units","ros_joint"},{"created_at",created_at_},
      {"joint_names",QJsonArray::fromStringList(joints_)},{"joint_units",QJsonArray::fromStringList(joint_units_)}};
    auto header=QJsonDocument(data).toJson(QJsonDocument::Compact);
    header.chop(1);
    header.append(",\"points\":[");
    if(header.size()+point_bytes_>max_bytes)throw std::runtime_error("Trajectory exceeds 64 MiB file limit");
    const auto path=directory_.filePath(id_+".json");if(QFile::exists(path))throw std::runtime_error("Trajectory ID already exists");
    QSaveFile output(path);output.setDirectWriteFallback(false);
    const auto fail=[&]{throw std::runtime_error("Trajectory save failed: "+output.errorString().toStdString());};
    if(!output.open(QIODevice::WriteOnly) || !output.setPermissions(QFileDevice::ReadOwner|QFileDevice::WriteOwner|QFileDevice::ReadGroup|QFileDevice::ReadOther) ||
       output.write(header)!=header.size())fail();
    for(const auto& chunk:chunks_)if(output.write(chunk)!=chunk.size())fail();
    if(output.write("]}",2)!=2 || !output.commit())fail();
    recording_=false;outcome_="saved";message_=reason+": "+name_;chunks_.clear();++revision_;publish();
  }
  void command(const Command::Request& request) {
    std::map<std::string,std::string> args;
    for(const auto& param:request.parameters)if(param.value.type!=rcl_interfaces::msg::ParameterType::PARAMETER_STRING ||
      !args.emplace(param.name,param.value.string_value).second)throw std::runtime_error("Expected unique string action, name and arm parameters");
    if(!args.count("action"))throw std::runtime_error("Expected action=start, stop or cancel");
    const auto action=args.at("action");
    if(action=="start"){
      if(args.size()!=3 || !args.count("name") || !args.count("arm"))throw std::runtime_error("Start requires exactly action, name and arm");
      if(recording_)throw std::runtime_error("A trajectory is already recording");
      const auto name=QString::fromStdString(args.at("name"));const auto arm=QString::fromStdString(args.at("arm"));
      if(!teachingNameValid(name))throw std::runtime_error("Use a unique 1–80 character trajectory name");
      if(teachingSides(arm).empty())throw std::runtime_error("Arm must be left, right or both");
      ensureUnique(name);
      QStringList selected;
      for(const auto& side:teachingSides(arm)){
        for(int i=1;i<=6;++i)selected<<side+"_joint"+QString::number(i);
        for(int i=1;i<=2;++i)selected<<side+"_gripper_joint"+QString::number(i);
      }
      const auto& variables=model_->getVariableNames();
      for(const auto& joint:selected)if(std::find(variables.begin(),variables.end(),joint.toStdString())==variables.end())throw std::runtime_error("Robot model lacks selected joint "+joint.toStdString());
      QStringList units;
      for(const auto& variable:selected){const auto* joint=model_->getJointOfVariable(variable.toStdString());
        if(joint->getVariableCount()!=1 || (joint->getType()!=moveit::core::JointModel::PRISMATIC && joint->getType()!=moveit::core::JointModel::REVOLUTE))
          throw std::runtime_error("Recording requires scalar revolute or prismatic joints");
        units<<(joint->getType()==moveit::core::JointModel::PRISMATIC?"m":"rad");
      }
      const auto previous_arm=arm_;const auto previous_joints=joints_;QJsonArray positions;
      try{arm_=arm;joints_=selected;checkHealth();positions=measuredPositions();}
      catch(...){arm_=previous_arm;joints_=previous_joints;throw;}
      id_=QUuid::createUuid().toString(QUuid::WithoutBraces);name_=name;created_at_=QDateTime::currentDateTimeUtc().toString(Qt::ISODateWithMs);
      joint_units_=units;
      first_stamp_=last_stamp_=rclcpp::Time(measured_.header.stamp).nanoseconds();last_capture_=std::chrono::steady_clock::now();
      chunks_.clear();samples_=0;point_bytes_=2; // Array brackets.
      appendPoint(encodePoint(0.,positions));
      duration_=0.;recording_=true;outcome_="recording";message_="Recording";++revision_;publish();
    }else if(action=="stop" || action=="cancel"){
      if(args.size()!=1)throw std::runtime_error("Stop/cancel requires only action");
      if(action=="cancel"){if(recording_)abort("Recording cancelled; nothing saved");else{message_="No active recording";++revision_;}return;}
      if(!recording_)throw std::runtime_error("No active recording to save");
      try{capture(true);if(recording_)finish("Saved");}catch(const std::exception& e){abort(QString::fromUtf8(e.what())+"; nothing saved");throw;}
    }else throw std::runtime_error("Action must be start, stop or cancel");
  }
};
}
int main(int argc,char** argv){
  rclcpp::init(argc,argv);
  try{auto node=rclcpp::Node::make_shared("rebot_teaching_trajectory",rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
    rebot_rviz_controls::TeachingTrajectory recorder(node);rclcpp::spin(node);
  }catch(const std::exception& e){RCLCPP_ERROR(rclcpp::get_logger("teaching_trajectory"),"%s",e.what());rclcpp::shutdown();return 1;}
  rclcpp::shutdown();return 0;
}
