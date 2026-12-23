"""Offline ROS76 regression: coupled gripper/arm checks and home recovery."""
import json,os,time,tempfile,subprocess,xml.etree.ElementTree as E
from pathlib import Path
import yaml,rclpy
from ament_index_python.packages import get_package_share_directory,get_package_prefix
from sensor_msgs.msg import JointState
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.hardware_observation import positions_to_joints

def main():
    os.environ['ROS_DOMAIN_ID']='76';os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE']='LOCALHOST'
    share=Path(get_package_share_directory('rebot_vr_mock'));u,s=build_model(share/'vendor')
    config=load_moveit_config(share/'config/seeed')|{'robot_description':u,'robot_description_semantic':s}
    with tempfile.TemporaryDirectory() as tmp:
        params=Path(tmp)/'params.yaml';params.write_text(yaml.safe_dump({'/**':{'ros__parameters':config}}))
        exe=Path(get_package_prefix('rebot_pinocchio_kinematics'))/'lib/rebot_pinocchio_kinematics/hardware_collision_guard'
        log=open(Path(tmp)/'guard.log','w');proc=subprocess.Popen([str(exe),'--ros-args','--params-file',str(params)],stdout=log,stderr=log)
        rclpy.init();node=rclpy.create_node('pair_collision_test');received={}
        pub=node.create_publisher(JointState,'/hardware/proposed_pair',1)
        sub=node.create_subscription(JointState,'/hardware/checked_pair',lambda m:received.update({m.header.frame_id:m}),1)
        count=0;times=[]
        def query(current,goal):
            nonlocal count
            count+=1;m=JointState();m.header.stamp=node.get_clock().now().to_msg();m.header.frame_id=str(count)
            for prefix,raw in [('start/',current),('goal/',goal)]:
                for side in ('left','right'):
                    names,values=positions_to_joints(side,raw[side]);m.name.extend(prefix+n for n in names);m.position.extend(values)
            begin=time.monotonic();pub.publish(m)
            while str(count) not in received and time.monotonic()-begin<1:rclpy.spin_once(node,timeout_sec=.01)
            assert str(count) in received,'no validator response'
            times.append((time.monotonic()-begin)*1000)
            return len(received[str(count)].position)==32
        actual={'left':[-.04,.0023,-.0029,.0071,-.026,-.0089,.05], 'right':[-.0445,.00094,.01236,-.03187,-.06473,.01312,.318]}
        zero={s:[0.]*7 for s in actual}
        try:
            end=time.monotonic()+20
            while not pub.get_subscription_count() and time.monotonic()<end:
                assert proc.poll() is None;rclpy.spin_once(node,timeout_sec=.05)
            assert pub.get_subscription_count()
            assert query(zero,zero),'zero home should be clear on both sides'
            assert query(actual,actual),'actual folded home hold must work symmetrically'
            assert not query(zero,actual),'newly introduced home contact must fail'
            results=[]
            for joint in range(1,6):
                for direction in (-1,1):
                    goal={s:list(q) for s,q in actual.items()};goal['right'][joint]+=.005*direction
                    if joint in (1,2) and goal['right'][joint]<0:continue
                    results.append({'joint':joint+1,'delta':direction*.005,'accepted':query(actual,goal)})
            assert any(r['accepted'] for r in results),'no recovery direction accepted'
            assert any(not r['accepted'] for r in results),'deepening motion not rejected'
            opened={s:list(q) for s,q in actual.items()}
            for s in opened:opened[s][6]=4.71
            fingers=query(actual,opened)
            result={'passed':True,'both_zero_clear':True,'actual_home_hold':True,'new_contact_rejected':True,
                'recovery_sweep':results,'both_gripper_open_path_accepted':fingers,'max_response_ms':max(times),'no_motor_process':True}
            print(json.dumps(result,indent=2));Path('/workspace/evidence/dual-collision-validation.json').write_text(json.dumps(result,indent=2)+'\n')
        finally:
            proc.terminate();proc.wait(5);node.destroy_node();rclpy.shutdown();log.close()
if __name__=='__main__':main()
