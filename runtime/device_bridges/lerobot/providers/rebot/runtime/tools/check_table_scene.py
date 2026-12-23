"""Query MoveIt's actual table collision geometry; never publish joint commands."""
import json
import time
from pathlib import Path
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState
from moveit_msgs.srv import GetStateValidity
from rebot_vr_mock.model import demo_positions


def main():
    rclpy.init()
    node=Node('table_scene_acceptance')
    positions={}
    node.create_subscription(JointState,'/joint_states',lambda m:positions.update(zip(m.name,m.position)),10)
    deadline=time.monotonic()+15
    while len(positions)<16 and time.monotonic()<deadline:
        rclpy.spin_once(node,timeout_sec=.1)
    assert len(positions)==16, positions
    client=node.create_client(GetStateValidity,'/check_state_validity')
    assert client.wait_for_service(timeout_sec=10)
    def check(values):
        req=GetStateValidity.Request()
        req.robot_state.joint_state.name=list(values)
        req.robot_state.joint_state.position=list(values.values())
        future=client.call_async(req)
        rclpy.spin_until_future_complete(node,future,timeout_sec=5)
        assert future.done() and future.result() is not None
        return future.result()
    ready=dict(positions)
    for side in ('left','right'):
        ready.update({f'{side}_joint{i}':v for i,v in enumerate(demo_positions(Path(__file__).resolve().parents[1]/'src/rebot_vr_mock/vendor'),1)})
    ready_result=check(ready)
    assert ready_result.valid, [(c.contact_body_1,c.contact_body_2) for c in ready_result.contacts]
    results={}
    for side in ('left','right'):
        for joint2 in (0.0,0.6,1.2,1.8,2.4,3.0):
            for joint3 in (0.0,0.6,1.2,1.8,2.4,3.0):
                candidate=ready | {f'{side}_joint2':joint2,f'{side}_joint3':joint3}
                result=check(candidate)
                contacts=[(c.contact_body_1,c.contact_body_2) for c in result.contacts]
                table_contacts=[p for p in contacts if 'table_top' in p and any(n.startswith(side+'_') for n in p)]
                if table_contacts:
                    assert not result.valid
                    results[side]={'joint2_rad':joint2,'joint3_rad':joint3,
                        'candidate_arm_positions_rad':[candidate[f'{side}_joint{i}'] for i in range(1,7)],
                        'fixture':'official seeed_demo with joint2/3 sweep, not home0',
                        'contacts':table_contacts,'valid':False}
                    break
            if side in results: break
        assert side in results, f'No {side} tabletop contact detected'
    Path('evidence/table-collision.json').write_text(json.dumps(results,indent=2))
    print('MoveIt ready pose valid; penetrating candidates rejected for BOTH arms with table_top contacts: PASS')
    node.destroy_node()
    rclpy.shutdown()

if __name__=='__main__':
    main()
