// Read-only hardware observer. This node has no motor, planning or execution client.
#include "rebot_rviz_controls/teaching_status.hpp"
#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/srv/set_parameters.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <std_msgs/msg/string.hpp>
#include <moveit/robot_model_loader/robot_model_loader.hpp>
#include <moveit/warehouse/state_storage.hpp>
#include <warehouse_ros/database_loader.h>
#include <QCryptographicHash>
#include <map>
#include <set>
#include <limits>

namespace rebot_rviz_controls {
class TeachingStore {
  using Save=rcl_interfaces::srv::SetParameters;
  rclcpp::Node::SharedPtr node_;
  robot_model_loader::RobotModelLoader model_loader_;
  moveit::core::RobotModelConstPtr model_;
  TeachingStatus hardware_;
  sensor_msgs::msg::JointState measured_;
  std::chrono::steady_clock::time_point received_{};
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr measured_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr status_sub_;
  rclcpp::Service<Save>::SharedPtr service_;
  std::string fingerprint_;
public:
  explicit TeachingStore(const rclcpp::Node::SharedPtr& node):node_(node),model_loader_(node,"robot_description",false),model_(model_loader_.getModel()) {
    if(!model_ || model_->getVariableNames().empty())throw std::runtime_error("Teaching save requires the complete robot model");
    QCryptographicHash hash(QCryptographicHash::Sha256);
    hash.addData(QByteArray::fromStdString(node_->get_parameter("robot_description").as_string()));
    hash.addData(QByteArray(1,'\0'));
    hash.addData(QByteArray::fromStdString(node_->get_parameter("robot_description_semantic").as_string()));
    fingerprint_=hash.result().toHex().toStdString();
    measured_sub_=node_->create_subscription<sensor_msgs::msg::JointState>("/hardware/joint_states",rclcpp::SensorDataQoS(),[this](sensor_msgs::msg::JointState::ConstSharedPtr msg){measured_=*msg;received_=std::chrono::steady_clock::now();});
    status_sub_=node_->create_subscription<std_msgs::msg::String>("/hardware/output_status",1,[this](std_msgs::msg::String::ConstSharedPtr msg){hardware_.update(msg->data);});
    service_=node_->create_service<Save>("/teaching/save",[this](Save::Request::SharedPtr request,Save::Response::SharedPtr response){
      rcl_interfaces::msg::SetParametersResult result;
      try {result.reason=save(*request);result.successful=true;}
      catch(const std::exception& e){result.reason=e.what();RCLCPP_WARN(node_->get_logger(),"Pose not saved: %s",e.what());}
      response->results.push_back(result); // One atomic operation, not independent parameter updates.
    });
  }
private:
  std::string save(const Save::Request& request) {
    std::map<std::string,std::string> args;
    for(const auto& param:request.parameters) {
      if(param.value.type!=rcl_interfaces::msg::ParameterType::PARAMETER_STRING ||
         (param.name!="state_name" && param.name!="arm") || !args.emplace(param.name,param.value.string_value).second)
        throw std::runtime_error("Expected exactly state_name:string and arm:string");
    }
    if(args.size()!=2)throw std::runtime_error("Expected exactly state_name:string and arm:string");
    auto name=QString::fromStdString(args.at("state_name"));const auto arm=QString::fromStdString(args.at("arm"));
    if(!name.isEmpty() && !teachingNameValid(name))throw std::runtime_error("Use a unique 1–80 character name: letters, numbers, spaces, _, - or .");
    if(teachingSides(arm).empty())throw std::runtime_error("Arm must be left, right or both");
    if(!hardware_.fresh())throw std::runtime_error("Hardware status missing, malformed or stale");
    if(!hardware_.healthy(arm))throw std::runtime_error("Selected arm disabled, released or faulted");
    if(!hardware_.stable(arm))throw std::runtime_error("Wait for teaching ACTIVE or HOLD before saving");
    const double age=node_->now().seconds()-rclcpp::Time(measured_.header.stamp).seconds();
    if(!std::isfinite(age) || age<0. || age>.25 || std::chrono::steady_clock::now()-received_>std::chrono::milliseconds(250))
      throw std::runtime_error("Measured joint feedback missing, stale or future dated");
    if(measured_.name.size()!=measured_.position.size())throw std::runtime_error("Malformed measured joint feedback");
    std::map<std::string,double> positions;
    for(size_t i=0;i<measured_.name.size();++i) {
      if(!std::isfinite(measured_.position[i]) || !positions.emplace(measured_.name[i],measured_.position[i]).second)
        throw std::runtime_error("Measured joints contain duplicate names or nonfinite positions");
    }
    moveit_msgs::msg::RobotState snapshot;snapshot.joint_state.header=measured_.header;snapshot.is_diff=false;
    for(const auto& joint:model_->getVariableNames()) {
      const auto found=positions.find(joint);
      if(found==positions.end())throw std::runtime_error("Incomplete measured snapshot; missing "+joint);
      snapshot.joint_state.name.push_back(joint);snapshot.joint_state.position.push_back(found->second);
    }
    // Serialized service callbacks protect duplicate checks among requests to
    // this node. Other warehouse writers must also choose distinct names.
    warehouse_ros::DatabaseLoader loader(node_);auto db=loader.loadDatabase();
    if(!db)throw std::runtime_error("Warehouse plugin unavailable");
    db->setParams(node_->get_parameter("warehouse_host").as_string(),0);
    if(!db->connect())throw std::runtime_error("Cannot connect to pose database");
    moveit_warehouse::RobotStateStorage storage(db);
    if(name.isEmpty()) {
      std::vector<std::string> names;storage.getKnownRobotStates(names);
      const QRegularExpression numbered("^pose_([0-9]+)$");
      qulonglong next=1;
      for(const auto& saved:names) {
        const auto match=numbered.match(QString::fromStdString(saved));if(!match.hasMatch())continue;
        bool valid=false;const auto number=match.captured(1).toULongLong(&valid);
        if(!valid || number==std::numeric_limits<qulonglong>::max())throw std::runtime_error("Automatic pose number exhausted; enter a name");
        if(number>=next)next=number+1;
      }
      name=QString("pose_%1").arg(next,3,10,QChar('0'));
    }
    const auto state_name=name.toStdString();const auto robot=model_->getName();
    if(storage.hasRobotState(state_name))throw std::runtime_error("Name already exists; choose a new pose name");
    storage.addRobotState(snapshot,state_name,robot);
    moveit_warehouse::RobotStateWithMetadata verified;
    if(!storage.getRobotState(verified,state_name,robot) || verified->joint_state!=snapshot.joint_state || verified->is_diff)
      throw std::runtime_error("Database write could not be verified; inspect Stored States before retrying");
    try {
      auto records=db->openCollectionPtr<std_msgs::msg::String>(moveit_warehouse::RobotStateStorage::DATABASE_NAME,"teaching_snapshots");
      auto metadata=records->createMetadata();metadata->append("state_name",state_name);metadata->append("robot",robot);
      QJsonObject details{{"source","/hardware/joint_states"},{"state_name",name},{"arm",arm},
        {"robot",QString::fromStdString(robot)},{"model_sha256",QString::fromStdString(fingerprint_)},
        {"measured_timestamp",rclcpp::Time(snapshot.joint_state.header.stamp).seconds()},
        {"saved_timestamp",teachingWallTime()},{"hardware_status",hardware_.state}};
      std_msgs::msg::String record;record.data=QJsonDocument(details).toJson(QJsonDocument::Compact).toStdString();records->insert(record,metadata);
      auto query=records->createQuery();query->append("state_name",state_name);query->append("robot",robot);
      if(records->findOne(query)->data!=record.data)throw std::runtime_error("Metadata readback mismatch");
    } catch(const std::exception& e) {
      throw std::runtime_error("Pose '"+state_name+"' was stored, but provenance failed: "+e.what()+". Inspect Stored States before retrying.");
    }
    return state_name+" — measured arms and grippers; load from MotionPlanning Stored States";
  }
};
}
int main(int argc,char** argv) {
  rclcpp::init(argc,argv);
  try {
    auto node=rclcpp::Node::make_shared("rebot_teaching_store",rclcpp::NodeOptions().automatically_declare_parameters_from_overrides(true));
    rebot_rviz_controls::TeachingStore store(node);rclcpp::spin(node);
  } catch(const std::exception& e){RCLCPP_ERROR(rclcpp::get_logger("teaching_store"),"%s",e.what());rclcpp::shutdown();return 1;}
  rclcpp::shutdown();return 0;
}
