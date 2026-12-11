// Exact-query LOCAL DLS and numerical defaults follow Seeed reBotArm_control_py
// inverse_kinematics.py at 6415d43130d1e143c70dc106096a857ac5556f81.
// Teleop approximate queries use position-priority nullspace rotation.
// See docs/rotation-ik.md for the task hierarchy and acceptance contract.
// See docs/configuration-audit.md for the MoveIt wrapper adaptations.
// Retained Pinocchio provenance: PINOCCHIO-LICENSE and docs/pinocchio-moveit.md.
#include <pinocchio/parsers/urdf.hpp>
#include <pinocchio/algorithm/model.hpp>
#include <pinocchio/algorithm/frames.hpp>
#include <pinocchio/algorithm/jacobian.hpp>
#include <pinocchio/algorithm/joint-configuration.hpp>
#include <pinocchio/spatial/explog.hpp>
#include <Eigen/Cholesky>
#include <Eigen/QR>
#include <moveit/kinematics_base/kinematics_base.hpp>
#include <moveit/robot_model/robot_model.hpp>
#include <pluginlib/class_list_macros.hpp>
#include <pluginlib/class_loader.hpp>
#include <chrono>
#include <algorithm>
#include <cmath>
#include <set>
#include <mutex>

namespace rebot_pinocchio_kinematics {
class PinocchioIK : public kinematics::KinematicsBase {
  using Pose=geometry_msgs::msg::Pose;
  using Error=moveit_msgs::msg::MoveItErrorCodes;
  using Options=kinematics::KinematicsQueryOptions;
  using Clock=std::chrono::steady_clock;
  pinocchio::Model model_;
  pinocchio::SE3 base_;
  pinocchio::FrameIndex tip_{};
  std::vector<std::string> names_,links_;
  std::vector<int> indices_;
  bool active_=false;
  bool rviz_position_priority_=false;
  std::unique_ptr<pluginlib::ClassLoader<kinematics::KinematicsBase>> position_loader_;
  std::shared_ptr<kinematics::KinematicsBase> position_solver_;
  mutable std::mutex position_mutex_;
  rclcpp::Logger logger_=rclcpp::get_logger("pinocchio_ik");

  bool configuration(const std::vector<double>& values, Eigen::VectorXd& q, bool project_seed=false) const {
    if(!active_ || values.size()!=names_.size()) return false;
    q=pinocchio::neutral(model_);
    for(size_t i=0;i<values.size();++i) {
      int j=indices_[i]; const double x=values[i];
      if(!std::isfinite(x)) return false;
      if(!project_seed && (x<model_.lowerPositionLimit[j]-1e-9 || x>model_.upperPositionLimit[j]+1e-9)) return false;
      q[j]=std::clamp(x,model_.lowerPositionLimit[j],model_.upperPositionLimit[j]);
    }
    return true;
  }
  static Pose pose(const pinocchio::SE3& t) {
    Pose p; auto v=t.translation(); Eigen::Quaterniond r(t.rotation());
    p.position.x=v.x();p.position.y=v.y();p.position.z=v.z();
    p.orientation.x=r.x();p.orientation.y=r.y();p.orientation.z=r.z();p.orientation.w=r.w();return p;
  }
public:
  bool initialize(const rclcpp::Node::SharedPtr& node,const moveit::core::RobotModel& robot,
                  const std::string& group,const std::string& base,const std::vector<std::string>& tips,double resolution) override {
    active_=false; logger_=node->get_logger();
    const auto* g=robot.getJointModelGroup(group);
    if(!g || !g->isChain() || tips.size()!=1 || g->getActiveJointModels().size()!=6) return false;
    storeValues(robot,group,base,tips,resolution);
    names_=g->getActiveJointModelNames();links_=g->getLinkModelNames();indices_.clear();
    try {
      std::string xml; if(!node->get_parameter("robot_description",xml)) return false;
      pinocchio::Model full;pinocchio::urdf::buildModelFromXML(xml,full);
      std::set<std::string> retained(names_.begin(),names_.end());
      std::vector<pinocchio::JointIndex> locked;
      for(pinocchio::JointIndex i=1;i<full.joints.size();++i) if(!retained.count(full.names[i])) locked.push_back(i);
      model_=pinocchio::buildReducedModel(full,locked,pinocchio::neutral(full));
      if(model_.nq!=6 || model_.nv!=6 || !model_.existFrame(base) || !model_.existFrame(tips[0])) return false;
      for(const auto& name:names_) {
        if(!model_.existJointName(name)) return false;
        const auto& joint=model_.joints[model_.getJointId(name)];
        if(joint.nq()!=1 || joint.nv()!=1 || joint.idx_q()!=joint.idx_v()) return false;
        indices_.push_back(joint.idx_q());
      }
      // Fixed-base arms only: never silently freeze a mobile parent of the group.
      const auto base_id=model_.getFrameId(base);
      if(model_.frames[base_id].parentJoint!=0) return false;
      pinocchio::Data data(model_);pinocchio::framesForwardKinematics(model_,data,pinocchio::neutral(model_));
      base_=data.oMf[base_id];tip_=model_.getFrameId(tips[0]);
      const auto prefix="robot_description_kinematics."+group;
      if(!node->has_parameter(prefix+".rviz_position_priority"))
        node->declare_parameter(prefix+".rviz_position_priority",false);
      node->get_parameter(prefix+".rviz_position_priority",rviz_position_priority_);
      if(rviz_position_priority_) {
        if(!node->has_parameter(prefix+".position_only_ik"))
          node->declare_parameter(prefix+".position_only_ik",false);
        bool position_only=false;node->get_parameter_or(prefix+".position_only_ik",position_only,false);
        if(!position_only)throw std::runtime_error("RViz position priority requires position_only_ik=true");
        position_loader_=std::make_unique<pluginlib::ClassLoader<kinematics::KinematicsBase>>(
          "moveit_core","kinematics::KinematicsBase");
        position_solver_=position_loader_->createSharedInstance("kdl_kinematics_plugin/KDLKinematicsPlugin");
        if(!position_solver_->initialize(node,robot,group,base,tips,resolution))
          throw std::runtime_error("RViz position-only KDL initialization failed");
      }
      active_=true;
      RCLCPP_INFO(logger_,"Pinocchio IK loaded: %s, %s -> %s (6 bounded joints)",group.c_str(),base.c_str(),tips[0].c_str());
      return true;
    } catch(const std::exception& e) {RCLCPP_ERROR(logger_,"Pinocchio initialization: %s",e.what());return false;}
  }
  const std::vector<std::string>& getJointNames() const override {return names_;}
  const std::vector<std::string>& getLinkNames() const override {return links_;}
  bool getPositionFK(const std::vector<std::string>& names,const std::vector<double>& values,std::vector<Pose>& poses) const override {
    poses.clear();Eigen::VectorXd q;if(!configuration(values,q))return false;
    for(const auto& name:names) if(name!=getBaseFrame() && std::find(links_.begin(),links_.end(),name)==links_.end())return false;
    pinocchio::Data data(model_);pinocchio::framesForwardKinematics(model_,data,q);
    for(const auto& name:names) {if(!model_.existFrame(name))return false;poses.push_back(pose(base_.actInv(data.oMf[model_.getFrameId(name)])));}
    return true;
  }
  bool getPositionIK(const Pose& p,const std::vector<double>& seed,std::vector<double>& out,Error& e,const Options& o=Options()) const override {
    return searchPositionIK(p,seed,getDefaultTimeout(),{},out,{},e,o);
  }
  bool searchPositionIK(const Pose& p,const std::vector<double>& seed,double t,std::vector<double>& out,Error& e,const Options& o=Options()) const override {
    return searchPositionIK(p,seed,t,{},out,{},e,o);
  }
  bool searchPositionIK(const Pose& p,const std::vector<double>& seed,double t,const std::vector<double>& limits,std::vector<double>& out,Error& e,const Options& o=Options()) const override {
    return searchPositionIK(p,seed,t,limits,out,{},e,o);
  }
  bool searchPositionIK(const Pose& p,const std::vector<double>& seed,double t,std::vector<double>& out,const IKCallbackFn& cb,Error& e,const Options& o=Options()) const override {
    return searchPositionIK(p,seed,t,{},out,cb,e,o);
  }
  bool searchPositionIK(const Pose& p,const std::vector<double>& seed,double timeout,const std::vector<double>& limits,std::vector<double>& out,const IKCallbackFn& cb,Error& e,const Options& options=Options()) const override {
    const auto start=Clock::now();out.clear();e.val=Error::NO_IK_SOLUTION;
    if(!std::isfinite(timeout) || timeout<=0) {e.val=Error::TIMED_OUT;return false;}
    // Exact unbounded planning uses the seed only as a numerical initial guess.
    // Project that local copy; never rewrite measured state or expand limits.
    // Preserve strict seed/step handling for bounded and approximate VR queries.
    Eigen::VectorXd q;if(!configuration(seed,q,limits.empty() && !options.return_approximate_solution)){e.val=Error::INVALID_ROBOT_STATE;return false;}
    Eigen::Vector3d xyz(p.position.x,p.position.y,p.position.z);
    Eigen::Quaterniond quat(p.orientation.w,p.orientation.x,p.orientation.y,p.orientation.z);
    if(!xyz.allFinite() || !quat.coeffs().allFinite() || std::abs(quat.norm()-1)>1e-3) {e.val=Error::INVALID_GOAL_CONSTRAINTS;return false;}
    Eigen::VectorXd lo=model_.lowerPositionLimit,hi=model_.upperPositionLimit;
    if(!limits.empty()) {
      if(limits.size()!=seed.size())return false;
      for(size_t i=0;i<limits.size();++i) {
        if(!std::isfinite(limits[i]) || limits[i]<0)return false;
        const int j=indices_[i];lo[j]=std::max(lo[j],q[j]-limits[i]);hi[j]=std::min(hi[j],q[j]+limits[i]);
      }
    }
    const pinocchio::SE3 target=base_*pinocchio::SE3(quat.normalized().toRotationMatrix(),xyz);
    // Per-call Data keeps concurrent MoveIt requests independent.
    pinocchio::Data data(model_);
    auto error_at=[&](const Eigen::VectorXd& x) {
      pinocchio::framesForwardKinematics(model_,data,x);
      return pinocchio::log6(data.oMf[tip_].actInv(target)).toVector().eval();
    };
    auto err=error_at(q);double norm=err.norm();
    // Only RViz translation drags may release the orientation target. Use the
    // official MoveIt KDL position-only solver with strict position success so
    // it retries other seeds rather than accepting a distant partial result.
    // Rotation-only, exact planning and bounded VR requests keep Pinocchio.
    if(rviz_position_priority_ && options.return_approximate_solution && limits.empty() &&
       (data.oMf[tip_].translation()-target.translation()).norm()>1e-4) {
      std::lock_guard<std::mutex> lock(position_mutex_);
      auto position_options=options;position_options.return_approximate_solution=false;
      const double remaining=timeout-std::chrono::duration<double>(Clock::now()-start).count();
      if(remaining<=0.) {e.val=Error::TIMED_OUT;return false;}
      return position_solver_->searchPositionIK(p,seed,remaining,limits,out,cb,e,position_options);
    }
    const double initial_norm=norm;
    // A smaller mixed m/rad norm is not enough for a teleop step: it can
    // improve orientation by sacrificing an already satisfied TCP position.
    // Use physical translation and SO(3) angle separately, with the existing
    // 1e-4 convergence tolerance. Compare to this call's initial errors, not
    // the previous iteration, so allowances cannot accumulate inside a solve.
    const double position_budget=std::max(1e-4,(data.oMf[tip_].translation()-target.translation()).norm());
    const double rotation_budget=std::max(1e-4,err.tail<3>().norm());

    auto finish=[&](bool exact) {
      if(!exact && (!options.return_approximate_solution || norm>=initial_norm-1e-12)) return false;
      std::vector<double> candidate;for(int j:indices_)candidate.push_back(q[j]);
      e.val=Error::SUCCESS;if(cb)cb(p,candidate,e);
      if(e.val!=Error::SUCCESS)return false;
      out=std::move(candidate);
      RCLCPP_INFO_ONCE(logger_,"Pinocchio searchPositionIK executed successfully for %s",getGroupName().c_str());
      return true;
    };
    for(int iteration=0;iteration<1000;++iteration) {
      if(std::chrono::duration<double>(Clock::now()-start).count()>=timeout) {e.val=Error::TIMED_OUT;return finish(false);}
      if(norm<1e-4) return finish(true);  // Seeed IKParams.tolerance
      pinocchio::computeJointJacobians(model_,data,q);pinocchio::updateFramePlacements(model_,data);
      pinocchio::Data::Matrix6x J(6,model_.nv);J.setZero();
      pinocchio::getFrameJacobian(model_,data,tip_,pinocchio::LOCAL,J);
      Eigen::VectorXd dq=Eigen::VectorXd::Zero(model_.nv);
      // Seeed CLIK pattern: remove limit-blocked columns and recompute the step.
      for(int pass=0;pass<=model_.nv;++pass) {
        if(options.return_approximate_solution) {
          // Task-priority teleop: correct TCP position, then rotate in its
          // Jacobian nullspace. A mixed norm alone trades metres for radians.
          const Eigen::MatrixXd Jp=J.topRows<3>();
          const Eigen::MatrixXd Jr=J.bottomRows<3>();
          auto position_solver=Jp.completeOrthogonalDecomposition();
          position_solver.setThreshold(1e-6);
          const Eigen::MatrixXd inverse=position_solver.pseudoInverse();
          const Eigen::MatrixXd nullspace=Eigen::MatrixXd::Identity(model_.nv,model_.nv)-inverse*Jp;
          const Eigen::Vector3d translation=data.oMf[tip_].rotation().transpose()*(target.translation()-data.oMf[tip_].translation());
          const Eigen::VectorXd position_step=inverse*translation;
          const Eigen::MatrixXd rotation_jacobian=Jr*nullspace;
          auto rotation_solver=rotation_jacobian.completeOrthogonalDecomposition();
          rotation_solver.setThreshold(1e-6);
          dq=.5*(position_step+nullspace*rotation_solver.solve(err.tail<3>()-Jr*position_step));
        } else {
          pinocchio::Data::Matrix6 system=J*J.transpose();
          system.diagonal().array()+=1e-6*std::max(1.0,norm*10.0);
          dq=.5*J.transpose()*system.ldlt().solve(err);
        }
        bool blocked=false;
        for(int j=0;j<model_.nv;++j) if((q[j]<=lo[j]+1e-10 && dq[j]<0) || (q[j]>=hi[j]-1e-10 && dq[j]>0)) {J.col(j).setZero();blocked=true;}
        if(!blocked)break;
      }
      if(!dq.allFinite())return false;
      if(dq.norm()<1e-12)return finish(false);
      bool accepted=false;double alpha=1;
      for(int trial=0;trial<8;++trial,alpha*=.5) {
        if(std::chrono::duration<double>(Clock::now()-start).count()>=timeout){e.val=Error::TIMED_OUT;return finish(false);}
        Eigen::VectorXd next=pinocchio::integrate(model_,q,alpha*dq).cwiseMax(lo).cwiseMin(hi);
        auto next_err=error_at(next);const double next_norm=next_err.norm();
        const bool task_errors_ok=!options.return_approximate_solution ||
          ((data.oMf[tip_].translation()-target.translation()).norm()<=position_budget+1e-12 &&
           next_err.tail<3>().norm()<=rotation_budget+1e-12);
        if(next_norm<norm && task_errors_ok) {q=next;err=next_err;norm=next_norm;accepted=true;break;}
      }
      if(!accepted)return finish(false);
    }
    return finish(false);
  }
};
}
PLUGINLIB_EXPORT_CLASS(rebot_pinocchio_kinematics::PinocchioIK,kinematics::KinematicsBase)
