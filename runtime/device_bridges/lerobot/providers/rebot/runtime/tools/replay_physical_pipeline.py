"""ROS76, synthetic VR + simulated motor sink. NEVER loads SDK or MotorBridge."""
import importlib.util,json,os,time,tempfile,subprocess,xml.etree.ElementTree as E
from pathlib import Path
from types import SimpleNamespace as NS
from collections import Counter
import numpy as np,yaml,rclpy
from ament_index_python.packages import get_package_share_directory,get_package_prefix
from sensor_msgs.msg import JointState
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.xr_sdk import FrameInbox
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('hardware_replay_module',ROOT/'tools/hardware_vr.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
initial={'left':[-.044,.0037,-.0034,.0072,-.0289,-.0022,4.679], 'right':[-.0262,.0134,.0172,-.0431,-.0565,-.0037,4.677]}
class Reader:
    def __init__(self,side):self.q=np.array(initial[side]);self.target=self.q.copy()
    def read(self):
        time.sleep(.008);self.q+=.35*(self.target-self.q);return self.q.tolist()
    def close(self):pass
class Hold:
    def __init__(self,reader,status):self.reader=reader;self.target=reader.read()[:6]
    def start(self):pass
    def stop(self):pass
    def tick(self,dt,provider,feedback):
        q,stamp=feedback;self.target=list(provider(q,stamp,time.monotonic()));self.reader.target[:6]=self.target;return q
class Grip:
    def __init__(self,reader,status):self.reader=reader;self.target=reader.q[6];self.tracking=False
    def start(self):pass
    def stop(self):pass
    def tick(self,q,stamp,provider):
        time.sleep(.008);goal=provider(time.monotonic())
        if goal is not None:self.target=goal;self.tracking=True
        elif self.tracking:self.target=q;self.tracking=False
        self.reader.target[6]=self.target
class SDK:
    def __init__(self,*a):self.inbox=FrameInbox()
    def start(self):pass
    def close(self):pass

def main():
    assert os.environ.get('ROS_DOMAIN_ID')=='76'
    share=Path(get_package_share_directory('rebot_vr_mock'));u,s=build_model(share/'vendor');root=E.fromstring(u)
    for c in root.findall('ros2_control'):root.remove(c)
    config=load_moveit_config(share/'config/seeed')|{'robot_description':E.tostring(root,encoding='unicode'),'robot_description_semantic':s,'command_duration_s':.02,'measured_hardware_model':True}
    m.PositionReader=Reader;m.HoldSession=Hold;m.GripperSession=Grip;m.SDKReader=SDK
    m.resolve_channels=lambda _:dict(left='left',right='right');m.RSStatus=lambda _:NS(close=lambda:None)
    with tempfile.TemporaryDirectory() as tmp:
        params=Path(tmp)/'params.yaml';params.write_text(yaml.safe_dump({'/**':{'ros__parameters':config}}));log=open(Path(tmp)/'nodes.log','w')
        exe=Path(get_package_prefix('rebot_pinocchio_kinematics'))/'lib/rebot_pinocchio_kinematics'
        procs=[subprocess.Popen([str(exe/name),'--ros-args','--params-file',str(params)],stdout=log,stderr=log) for name in ('pinocchio_pose_bridge',)]
        rclpy.init();node=m.HardwareVR(NS(drive=True,sdk='UNUSED',status_file=None));counts=Counter();start=time.monotonic()
        subs=[node.create_subscription(JointState,f'/{side}/ik_targets',lambda msg,s=side:counts.update([s+('_ik_valid' if msg.position else '_ik_empty')]),1) for side in ('left','right')]
        def frame():
            elapsed=time.monotonic()-start
            hands={}
            for side in ('left','right'):
                h=min(.03,max(0.,elapsed-4)*.01)
                hands[side]={'pose':f'0,{h},0,0,0,0,1','grip':1. if elapsed>=3.5 else 0.,'trigger':0.,'primaryButton':2.5<=elapsed<3.,'secondaryButton':False}
            raw=json.dumps({'value':{'timeStampNs':time.monotonic_ns(),'Input':1,'appState':{'focus':True},'Controller':hands}})
            node.sdk.inbox.put(('frame','REPLAY',raw,time.time(),time.monotonic()))
        timer=node.create_timer(.011,frame)
        end=time.monotonic()+10
        try:
            while time.monotonic()<end:
                rclpy.spin_once(node,timeout_sec=.01)
                for side in initial:counts.update([side+("_tracking" if node.tracking[side] else "_hold")])
            result={'fault':node.fault,'last_input_error':node.last_input_error,'input':node.input_count,'ik':node.ik_count,
                'counts':dict(counts),'arm_delta':{s:(node.readers[s].q[:6]-initial[s][:6]).tolist() for s in initial}}
            print(json.dumps(result,indent=2));Path(os.environ.get('REPLAY_OUTPUT',str(ROOT/'evidence/physical-pipeline-replay.json'))).write_text(json.dumps(result,indent=2))
        finally:
            node.close();node.destroy_node();rclpy.shutdown()
            for p in procs:p.terminate();p.wait(5)
            log.close()
if __name__=='__main__':main()
