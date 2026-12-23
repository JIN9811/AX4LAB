#include "../src/recovery_bounds.hpp"
#include <stdexcept>
#include <iostream>
#include <limits>
void check(bool value){if(!value)throw std::runtime_error("recovery numeric regression");}
int main(){
 double out=0.;
 check(recovery_bounds::correct(-.030707882200,-.030707886359,0.,3.14,out));check(out==-.030707882200);
 check(recovery_bounds::correct(.000003843645,-.000014435594,0.,3.14,out));check(out==0.);
 check(recovery_bounds::correct(3.16,3.160000004,0.,3.14,out));check(out==3.16);
 check(recovery_bounds::correct(3.139,3.140014,0.,3.14,out));check(out==3.14);
 check(recovery_bounds::correct(-.03,-.02,0.,3.14,out));check(out==-.02);
 check(!recovery_bounds::correct(-.03,-.0302,0.,3.14,out));
 check(!recovery_bounds::correct(.0001,-.0002,0.,3.14,out));
 check(!recovery_bounds::correct(3.16,3.1602,0.,3.14,out));
 check(!recovery_bounds::correct(0.,std::numeric_limits<double>::quiet_NaN(),0.,3.14,out));
 double previous=-.03;
 for(int i=0;i<10000;++i){check(recovery_bounds::correct(previous,previous-.00001,0.,3.14,out));check(recovery_bounds::allowed(previous,out,0.,3.14));previous=out;}
 check(previous==-.03);std::cout<<"PASS numeric correction, strict bounds, no accumulated outward drift\n";
}
