#include "rebot_bt_console/planning_scene_factory.hpp"
#include <urdf_parser/urdf_parser.h>
#include <srdfdom/model.h>
#include <rclcpp/rclcpp.hpp>
#include <iostream>
int main(int argc,char**argv) {
 rclcpp::init(argc,argv);int failures=0;
 auto check=[&](bool okay,const char* name){std::cout<<(okay?"PASS ":"FAIL ")<<name<<std::endl;failures+=!okay;};
 auto urdf=urdf::parseURDF(R"(<robot name="factory"><link name="base"/><link name="tip"><collision><geometry><sphere radius="0.1"/></geometry></collision></link><joint name="joint" type="prismatic"><parent link="base"/><child link="tip"/><axis xyz="1 0 0"/><limit lower="-2" upper="2" effort="10" velocity="1"/></joint></robot>)");
 auto srdf=std::make_shared<srdf::Model>();srdf->initString(*urdf,"<robot name='factory'><group name='arm'><joint name='joint'/></group></robot>");
 auto model=std::make_shared<moveit::core::RobotModel>(urdf,srdf);
 rebot_bt::PlanningSceneFactory factory(model);
 moveit_msgs::msg::PlanningScene first;first.robot_model_name="factory";
 first.robot_state.joint_state.name={"joint"};first.robot_state.joint_state.position={0.};
 moveit_msgs::msg::CollisionObject object;object.id="fixture";object.header.frame_id="base";object.operation=object.ADD;
 shape_msgs::msg::SolidPrimitive shape;shape.type=shape.SPHERE;shape.dimensions={.1};object.primitives={shape};geometry_msgs::msg::Pose pose;pose.orientation.w=1.;object.primitive_poses={pose};first.world.collision_objects={object};
 first.allowed_collision_matrix.entry_names={"tip","fixture","tool"};moveit_msgs::msg::AllowedCollisionEntry entry;entry.enabled={true,true,true};first.allowed_collision_matrix.entry_values={entry,entry,entry};
 moveit_msgs::msg::AttachedCollisionObject attached;attached.link_name="tip";attached.object=object;attached.object.id="tool";attached.object.header.frame_id="tip";attached.touch_links={"tip"};first.robot_state.attached_collision_objects={attached};
 {auto scene=factory.create(first);
  check(scene->getWorld()->hasObject("fixture"),"current fixture applied");
  check(scene->getCurrentState().hasAttachedBody("tool"),"current attached tool applied");
  check(!scene->isStateColliding("arm"),"current ACM applied");}
 auto original=factory.create(first);
 auto repeated=factory.create(first);
 const auto original_shape=original->getWorld()->getObject("fixture")->shapes_[0];
 check(original_shape==repeated->getWorld()->getObject("fixture")->shapes_[0],"identical snapshot reuses collision shapes");
 repeated->getWorldNonConst()->removeObject("fixture");
 repeated->getCurrentStateNonConst().clearAttachedBodies();
 auto isolated=factory.create(first);
 check(isolated->getWorld()->hasObject("fixture") && isolated->getCurrentState().hasAttachedBody("tool"),"request mutations cannot alter cached snapshot");
 auto second=first;second.allowed_collision_matrix={};second.robot_state.attached_collision_objects.clear();
 auto s2=factory.create(second);check(s2->isStateColliding("arm"),"new ACM restores collision");check(!s2->getCurrentState().hasAttachedBody("tool"),"removed attachment not retained");
 check(factory.create(first)->getWorld()->getObject("fixture")->shapes_[0]==original_shape,"alternating request phases retain exact snapshot");
 second.world.collision_objects[0].primitive_poses[0].position.x=1.;auto moved=factory.create(second);check(!moved->isStateColliding("arm"),"moved fixture applied immediately");
 second.robot_state.joint_state.position[0]=1.;auto state=factory.create(second);check(state->isStateColliding("arm"),"fresh joint pose applied immediately");
 second.world.collision_objects.clear();auto empty=factory.create(second);check(!empty->getWorld()->hasObject("fixture")&&!empty->isStateColliding("arm"),"removed world object not retained");
 check(s2->isStateColliding("arm"),"later request does not mutate previous scene");
 check(factory.create(first)->getWorld()->getObject("fixture")->shapes_[0]!=original_shape,"older snapshots are evicted instead of accumulating");
 second.is_diff=true;bool rejected=false;try{factory.create(second);}catch(const std::exception&){rejected=true;}check(rejected,"partial scene rejected");
 {
  rebot_bt::PlanningSceneFactory states(model);
  auto before=states.create(first);
  auto world_shape=before->getWorld()->getObject("fixture")->shapes_[0];
  auto changed=first;changed.robot_state.joint_state.position[0]=.5;
  changed.robot_state.attached_collision_objects.clear();
  auto after=states.create(changed);
  check(after->getWorld()->getObject("fixture")->shapes_[0]==world_shape,"joint-only changes reuse exact world geometry");
  check(after->getCurrentState().getVariablePosition("joint")==.5,"reused world has fresh joints");
  check(!after->getCurrentState().hasAttachedBody("tool"),"reused world clears removed attachments");
  check(before->getCurrentState().getVariablePosition("joint")==0. && before->getCurrentState().hasAttachedBody("tool"),"state updates do not mutate the previous snapshot");
  changed.robot_state.attached_collision_objects={attached};
  auto restored=states.create(changed);
  check(restored->getCurrentState().hasAttachedBody("tool"),"reused world adds current attachment");
  for(int i=0;i<20;++i){
   changed.robot_state.joint_state.position[0]=.01*i;
   auto next=states.create(changed);
   check(next->getWorld()->getObject("fixture")->shapes_[0]==world_shape,"changing states retain immutable world shapes");
   check(next->getParent() && !next->getParent()->getParent(),"state snapshots do not accumulate parent chains");
  }
  changed.world.collision_objects[0].primitives[0].dimensions[0]=.2;
  auto resized=states.create(changed);
  check(resized->getWorld()->getObject("fixture")->shapes_[0]!=world_shape,"changed geometry cannot reuse the old shape");
 }
 rclcpp::shutdown();return failures?1:0;
}
