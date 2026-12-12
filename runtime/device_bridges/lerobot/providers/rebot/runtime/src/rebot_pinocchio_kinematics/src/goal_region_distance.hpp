#pragma once
/*********************************************************************
 * Software License Agreement (BSD License)
 *
 *  Copyright (c) 2011, Willow Garage, Inc.
 *  All rights reserved.
 *
 *  Redistribution and use in source and binary forms, with or without
 *  modification, are permitted provided that the following conditions
 *  are met:
 *
 *   * Redistributions of source code must retain the above copyright
 *     notice, this list of conditions and the following disclaimer.
 *   * Redistributions in binary form must reproduce the above
 *     copyright notice, this list of conditions and the following
 *     disclaimer in the documentation and/or other materials provided
 *     with the distribution.
 *   * Neither the name of Willow Garage nor the names of its
 *     contributors may be used to endorse or promote products derived
 *     from this software without specific prior written permission.
 *
 *  THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 *  "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 *  LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS
 *  FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
 *  COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT,
 *  INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
 *  BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
 *  LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
 *  CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 *  LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN
 *  ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
 *  POSSIBILITY OF SUCH DAMAGE.
 *********************************************************************/

// Orientation residual follows MoveIt Jazzy kinematic_constraint.cpp (BSD).
// https://github.com/moveit/moveit2/blob/jazzy/moveit_core/kinematic_constraints/src/kinematic_constraint.cpp
#include <moveit/kinematic_constraints/kinematic_constraint.hpp>
#include <moveit/robot_model/revolute_joint_model.hpp>
#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
namespace transit_clearance {
inline void finiteGoal(std::initializer_list<double> values) {
  for(double value:values)if(!std::isfinite(value))throw std::invalid_argument("Nonfinite clearance goal");
}
inline void validateGoal(const moveit_msgs::msg::JointConstraint& c) {
  finiteGoal({c.position,c.tolerance_above,c.tolerance_below});
}
inline void validateGoal(const moveit_msgs::msg::OrientationConstraint& c) {
  finiteGoal({c.orientation.x,c.orientation.y,c.orientation.z,c.orientation.w,
              c.absolute_x_axis_tolerance,c.absolute_y_axis_tolerance,c.absolute_z_axis_tolerance});
}
inline void validateGoal(const moveit_msgs::msg::PositionConstraint& c) {
  finiteGoal({c.target_point_offset.x,c.target_point_offset.y,c.target_point_offset.z});
  if(!c.constraint_region.meshes.empty())throw std::invalid_argument("Clearance position goal meshes are unsupported");
  for(const auto& primitive:c.constraint_region.primitives)for(double d:primitive.dimensions)finiteGoal({d});
  for(const auto& p:c.constraint_region.primitive_poses)
    finiteGoal({p.position.x,p.position.y,p.position.z,p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w});
}

inline double goalDistance(const kinematic_constraints::JointConstraint& c,const moveit::core::RobotState& s) {
  double delta=s.getVariablePosition(c.getJointVariableIndex())-c.getDesiredJointPosition();
  const auto* joint=c.getJointModel();
  if(joint->getType()==moveit::core::JointModel::REVOLUTE &&
     static_cast<const moveit::core::RevoluteJointModel*>(joint)->isContinuous())delta=std::remainder(delta,2.*M_PI);
  return std::max({0.,delta-c.getJointToleranceAbove(),-delta-c.getJointToleranceBelow()});
}
inline void validateRegions(const kinematic_constraints::PositionConstraint& c) {
  if(c.getConstraintRegions().empty())throw std::invalid_argument("Empty clearance goal region");
  for(const auto& b:c.getConstraintRegions())
    if(b->getType()!=shapes::SPHERE&&b->getType()!=shapes::BOX&&b->getType()!=shapes::CYLINDER)
      throw std::invalid_argument("Clearance position goals support sphere, box and cylinder regions");
}
inline double goalDistance(const kinematic_constraints::PositionConstraint& c,const moveit::core::RobotState& s) {
  Eigen::Vector3d point=s.getGlobalLinkTransform(c.getLinkModel())*c.getLinkOffset();
  if(c.mobileReferenceFrame())point=s.getFrameTransform(c.getReferenceFrame()).inverse()*point;
  double best=std::numeric_limits<double>::infinity();
  for(const auto& b:c.getConstraintRegions()) {
    const Eigen::Vector3d p=b->getPose().inverse()*point;const auto d=b->getScaledDimensions();double gap=0.;
    if(b->getType()==shapes::SPHERE)gap=std::max(0.,p.norm()-d.at(0));
    else if(b->getType()==shapes::BOX)gap=(p.cwiseAbs()-.5*Eigen::Vector3d(d.at(0),d.at(1),d.at(2))).cwiseMax(0.).norm();
    else if(b->getType()==shapes::CYLINDER)gap=std::hypot(std::max(0.,p.head<2>().norm()-d.at(0)),std::max(0.,std::abs(p.z())-.5*d.at(1)));
    else throw std::invalid_argument("Unsupported clearance position region");
    best=std::min(best,gap);
  }
  return best;
}
inline double goalDistance(const kinematic_constraints::OrientationConstraint& c,const moveit::core::RobotState& s) {
  Eigen::Matrix3d target=c.getDesiredRotationMatrix();
  if(c.mobileReferenceFrame())target=s.getFrameTransform(c.getReferenceFrame()).linear()*target;
  const Eigen::Matrix3d r=target.transpose()*s.getGlobalLinkTransform(c.getLinkModel()).linear();
  Eigen::Vector3d error;
  if(c.getParameterizationType()==moveit_msgs::msg::OrientationConstraint::ROTATION_VECTOR) {
    const Eigen::AngleAxisd aa(r);error=(c.getDesiredRotationMatrixInRefFrame()*(aa.axis()*aa.angle())).cwiseAbs();
  } else {
    const double cosine=std::sqrt((r(0,0)*r(0,0)+r(0,1)*r(0,1)+r(1,2)*r(1,2)+r(2,2)*r(2,2))/2.);
    error.y()=std::atan2(r(0,2),cosine);
    if(cosine>4.*std::numeric_limits<double>::epsilon()) {
      error.x()=std::atan2(-r(1,2),r(2,2));error.z()=std::atan2(-r(0,1),r(0,0));
    } else {
      error.x()=r(0,2)>0.?std::atan2(r(1,0)+r(2,1),r(1,1)-r(2,0)):
                                    std::atan2(r(2,1)-r(1,0),r(1,1)+r(2,0));
      error.z()=0.;
      if(std::abs(std::remainder(error.x(),2.*M_PI))>c.getZAxisTolerance()+std::numeric_limits<double>::epsilon()) {
        error.z()=error.x();error.x()=0.;
      }
    }
    error=error.unaryExpr([](double a){return std::abs(std::remainder(a,2.*M_PI));});
  }
  return std::max(0.,(error-Eigen::Vector3d(c.getXAxisTolerance(),c.getYAxisTolerance(),c.getZAxisTolerance())).maxCoeff());
}
}
