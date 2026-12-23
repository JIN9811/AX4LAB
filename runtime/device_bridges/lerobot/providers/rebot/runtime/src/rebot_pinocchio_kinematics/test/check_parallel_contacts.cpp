#include "../src/parallel_contacts.hpp"
#include <urdf_parser/urdf_parser.h>
#include <srdfdom/model.h>
#include <rclcpp/rclcpp.hpp>
#include <iostream>
#include <set>
#include <mutex>
int main(int argc,char**argv){
 rclcpp::init(argc,argv);int failures=0;
 auto check=[&](bool ok,const char* name){std::cout<<(ok?"PASS ":"FAIL ")<<name<<std::endl;failures+=!ok;};
 auto urdf=urdf::parseURDF(R"(<robot name="contacts"><link name="base"/><link name="tip"><collision><geometry><sphere radius="0.1"/></geometry></collision></link><joint name="joint" type="prismatic"><parent link="base"/><child link="tip"/><axis xyz="1 0 0"/><limit lower="-2" upper="2" effort="10" velocity="1"/></joint><link name="inactive"><collision><geometry><sphere radius="0.1"/></geometry></collision></link><joint name="other" type="prismatic"><parent link="base"/><child link="inactive"/><origin xyz="0 1 0"/><axis xyz="1 0 0"/><limit lower="-2" upper="2" effort="10" velocity="1"/></joint></robot>)");
 auto srdf=std::make_shared<srdf::Model>();srdf->initString(*urdf,"<robot name='contacts'><group name='arm'><joint name='joint'/></group></robot>");
 auto model=std::make_shared<moveit::core::RobotModel>(urdf,srdf);
 auto scene=std::make_shared<planning_scene::PlanningScene>(model);
 moveit_msgs::msg::CollisionObject object;object.id="fixture";object.header.frame_id="base";object.operation=object.ADD;
 shape_msgs::msg::SolidPrimitive shape;shape.type=shape.SPHERE;shape.dimensions={.1};object.primitives={shape};geometry_msgs::msg::Pose pose;pose.orientation.w=1.;object.primitive_poses={pose};scene->processCollisionObjectMsg(object);
 auto state=scene->getCurrentState();state.update();
 std::vector<std::string> names{"joint"};std::vector<std::vector<double>> points;
 for(int i=0;i<160;++i)points.push_back({-.4+i*.005});
 auto run=[&](size_t workers){return home_contact::sampleContacts(scene,state,names,points,workers);};
 const auto parallel=run(4),serial=run(1);
 check(parallel.size()==points.size(),"every input sample has a result");
 bool equal=true;for(size_t i=0;i<points.size();++i)equal&=parallel[i]==serial[i];
 check(equal,"parallel contact depths preserve original order");
 check(parallel.front().empty()&&!parallel[80].empty()&&parallel.back().empty(),"collision in the middle is retained");
 scene->getAllowedCollisionMatrixNonConst().setEntry("tip","fixture",true);
 auto allowed=run(4);check(allowed[80].empty(),"fresh ACM applied per request");
 object.id="inactive_fixture";object.primitive_poses[0].position.y=1.;scene->processCollisionObjectMsg(object);
 auto inactive=run(4);check(!inactive.front().empty(),"inactive arm collisions are still checked");
 scene->getWorldNonConst()->removeObject("inactive_fixture");
 moveit_msgs::msg::AttachedCollisionObject tool;tool.link_name="tip";tool.touch_links={"tip"};tool.object=object;tool.object.id="tool";tool.object.header.frame_id="tip";tool.object.primitive_poses[0].position.y=0.;tool.object.primitive_poses[0].position.x=.3;scene->processAttachedCollisionObjectMsg(tool);state=scene->getCurrentState();state.update();
 auto attached=run(4);check(!attached[20].empty(),"attached tool contact is retained");
 std::reverse(points.begin(),points.end());
 const auto full=run(1);
 const auto first_collision=std::find_if(full.begin(),full.end(),[](const auto& depths){return !depths.empty();});
 const size_t count=std::distance(full.begin(),first_collision)+1;
 const auto rejected=home_contact::sampleContacts(scene,state,names,points,20,[](const auto& depths){return depths.empty();});
 check(count>1&&count<points.size()&&rejected==std::vector<home_contact::Depths>(full.begin(),full.begin()+count),"early stop retains exactly the serial prefix through first collision");
 bool worker_threw=false;try{home_contact::sampleContacts(scene,state,names,points,4,[](const auto&)->bool{throw std::runtime_error("failure");});}catch(const std::runtime_error&){worker_threw=true;}check(worker_threw,"worker exception is propagated");
 points={{}};bool threw=false;try{run(4);}catch(const std::invalid_argument&){threw=true;}check(threw,"partial sample rejected");
 points={{.8}};check(run(4)==run(1),"short path retains serial result");
 points.clear();check(run(4).empty(),"empty batch returns no samples");
 rclcpp::shutdown();return failures?1:0;
}
