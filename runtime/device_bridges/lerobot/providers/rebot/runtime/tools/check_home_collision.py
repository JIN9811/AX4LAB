"""Read-only differential collision diagnostic; no motor access or commands."""
import json
import rclpy
from sensor_msgs.msg import JointState
from moveit_msgs.srv import GetStateValidity
rclpy.init();n=rclpy.create_node('compare_home_collision');states=[]
sub=n.create_subscription(JointState,'/joint_states',lambda m:states.append(m),1)
while not states:rclpy.spin_once(n,timeout_sec=1)
actual=dict(zip(states[-1].name,states[-1].position));client=n.create_client(GetStateValidity,'/check_state_validity')
assert client.wait_for_service(timeout_sec=5)
result={'actual':actual,'cases':{}}
for label,source in [('actual',None),('zeros','zero'),('both_as_left','left'),('both_as_right','right')]:
    values=dict(actual)
    for side in ('left','right'):
        for j in [f'joint{i}' for i in range(1,7)]+['gripper_joint1','gripper_joint2']:
            if source:values[f'{side}_{j}']=0. if source=='zero' else actual[f'{source}_{j}']
    result['cases'][label]={}
    for side in ('left','right'):
        req=GetStateValidity.Request();req.group_name=side+'_arm'
        req.robot_state.joint_state.name=list(values);req.robot_state.joint_state.position=list(values.values())
        f=client.call_async(req);rclpy.spin_until_future_complete(n,f,timeout_sec=5);v=f.result()
        result['cases'][label][side]={'valid':v.valid,'contacts':[[c.contact_body_1,c.contact_body_2,c.depth] for c in v.contacts]}
print(json.dumps(result,indent=2));n.destroy_node();rclpy.shutdown()
