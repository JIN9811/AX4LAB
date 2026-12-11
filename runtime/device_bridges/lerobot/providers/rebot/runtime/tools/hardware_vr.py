"""Quest relative pose / collision-checked Pinocchio / dual physical RS arms.

Default shadow mode sends no commands. --drive allows explicit X activation
of both arms and force-limited grippers at their measured position.
"""
import argparse,json,os,signal,time
from concurrent.futures import ThreadPoolExecutor,wait
from pathlib import Path
import rclpy
from rclpy.signals import SignalHandlerOptions
from rclpy.node import Node
from tf2_ros import TransformException
from sensor_msgs.msg import JointState
from geometry_msgs.msg import PoseStamped
from std_msgs.msg import String
from std_srvs.srv import Trigger
from rebot_vr_mock.hardware_observation import PositionReader,resolve_channels,positions_to_joints
from rebot_vr_mock.hardware_hold import HoldSession
from rebot_vr_mock.rs_status import RSStatus
from rebot_vr_mock.hardware_gripper import GripperSession,OPEN_POSITION
from rebot_vr_mock.measured_kinematics import MeasuredKinematics
from rebot_vr_mock.hardware_vr_gate import HardwareVRGate
from rebot_vr_mock.control import Clutch,InputGuard,source_monotonic_time
from rebot_vr_mock.mapping import parse_packet,controller_in_base
from rebot_vr_mock.xr_sdk import SDKReader
from rebot_vr_mock.xr_input import FrameDecoder

SIDES=('left','right')
from rebot_vr_mock.side_identity import ADAPTER_SERIALS as SERIALS, CONTROLLER_TO_ARM

class HardwareVR(Node):
    def __init__(self,args):
        super().__init__('physical_vr_adapter')
        self.args=args;self.readers={};self.status_readers={};self.sessions={};self.grippers={};self.sdk=None
        self.pool=ThreadPoolExecutor(max_workers=2)
        self.gates={s:HardwareVRGate(s) for s in SIDES}
        self.clutches={s:Clutch() for s in SIDES};self.input_guards={s:InputGuard() for s in SIDES}
        self.triggers={s:0. for s in SIDES};self.tracking={s:False for s in SIDES}
        self.decoder=FrameDecoder(None);self.fault=''
        self.input_count=0;self.ik_count=0;self.feedback_count=0;self.last_control=time.monotonic()
        self.raw={};self.input_reason='waiting';self.max_work_ms=0.;self.start_time=time.monotonic()
        self.kinematics=MeasuredKinematics(Path(__file__).resolve().parents[1]/'src/rebot_vr_mock/vendor/RS/urdf/ReBot_Arm_RS.urdf')
        self.last_input_error=''
        self.states=self.create_publisher(JointState,'/joint_states',1)
        self.poses={s:self.create_publisher(PoseStamped,f'/{s}/target_pose',1) for s in SIDES}
        self.status=self.create_publisher(String,'/hardware/vr_status',1)
        self.accepted=self.create_publisher(JointState,'/hardware/accepted_targets',1)
        for side in SIDES:
            self.create_subscription(JointState,f'/{side}/ik_targets',lambda m,s=side:self.on_ik(s,m),1)
        self.create_service(Trigger,'/hardware/enable',self.enable)
        self.create_service(Trigger,'/hardware/hold',self.hold)
        try:
            self.channels=resolve_channels(SERIALS)
            for side,ch in self.channels.items():
                self.readers[side]=PositionReader(ch)
                if args.drive:self.status_readers[side]=RSStatus(ch)
            self.sdk=SDKReader(args.sdk);self.sdk.start()
        except BaseException:
            self.close();raise
        self.create_timer(.01,self.control)
        self.create_timer(.005,self.input_tick)
        self.create_timer(.25,self.publish_status)
        self.get_logger().info('DUAL PHYSICAL VR: '+('X enables both arms/grippers at measured position; Y holds' if args.drive else 'SHADOW: no motor commands'))

    def enable(self,req,response):
        try:
            if self.fault:raise RuntimeError(self.fault)
            now=time.monotonic()
            for side in SIDES:self.gates[side].enable(now);self.clutches[side].release()
            if self.args.drive and not self.sessions:
                for side in SIDES:
                    self.sessions[side]=HoldSession(self.readers[side],self.status_readers[side])
                    self.grippers[side]=GripperSession(self.readers[side],self.status_readers[side])
                def start(side):
                    self.sessions[side].start();self.grippers[side].start()
                futures=[self.pool.submit(start,s) for s in SIDES]
                # Drain both before cleanup, including partial enable failures.
                errors=[]
                for f in futures:
                    try:f.result()
                    except Exception as exc:errors.append(exc)
                if errors:raise errors[0]
            acquired=time.monotonic()
            futures={s:self.pool.submit(self.readers[s].read) for s in SIDES}
            wait(list(futures.values()))
            for side,f in futures.items():self.gates[side].feedback(f.result()[:6],acquired)
            self.last_control=time.monotonic()
            response.success=True;response.message='Both arms/grippers ready; hold the corresponding grip to control'
        except Exception as exc:
            response.success=False;response.message=str(exc)
            if self.sessions:self.trip(exc)
            else:self.hold(None,Trigger.Response())
        return response

    def hold(self,req,response):
        for s in SIDES:self.gates[s].hold();self.clutches[s].release()
        response.success=True;response.message='Hold; release both grips and press X to resume';return response

    def stop_sessions(self):
        """Request HOLD; do not clear sessions or release any motor torque."""
        for obj in (*self.grippers.values(),*self.sessions.values()):obj.stop()

    def trip(self,exc):
        first=not self.fault
        if first:self.fault=str(exc)
        self.hold(None,Trigger.Response())
        if first:self.stop_sessions()
        self.get_logger().error('FAULT: '+str(exc)+'; torque release not requested')

    def on_ik(self,side,msg):
        gate=self.gates[side]
        try:
            values=gate.mapping.validate(msg.name,msg.position)
            stamp=source_monotonic_time(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9,
                self.get_clock().now().nanoseconds/1e9,time.monotonic(),.1)
            gate.ik(values,stamp);self.ik_count+=1
        except ValueError:gate.candidate=None

    def tcp(self,side):
        if not 0<=time.monotonic()-self.gates[side].feedback_time<=.1:
            raise RuntimeError('Measured joints stale at clutch')
        return self.kinematics.tcp(self.raw[side])

    def input_tick(self):
        messages=[]
        try:
            for item in self.sdk.inbox.take():
                if item[0]=='event':
                    if item[1] in (8,32):messages+=self.decoder.invalidate(time.time(),'SDK disconnected')
                else:
                    _,device,raw,wall,mono=item
                    messages+=self.decoder.feed(device,raw,time.time(),now_mono=time.monotonic(),receipt_mono=mono)
            messages+=self.decoder.expire(time.time(),now_mono=time.monotonic())
            for m in messages:
                if m['type']=='reset':self.hold(None,Trigger.Response());continue
                if m['type']=='arm':
                    response=self.enable(None,Trigger.Response());self.input_reason=response.message
                    if not response.success:self.get_logger().warning(response.message)
                    continue
                if m['type']!='input':continue
                p=parse_packet(m['packet']);side=CONTROLLER_TO_ARM[p['side']];gate=self.gates[side];clutch=self.clutches[side]
                self.input_count+=1
                now=time.monotonic();valid=self.input_guards[side].accept(p['seq'],p['timestamp'],time.time(),p['valid'])
                source=now-max(0.,time.time()-p['timestamp']);gate.input(p['grip'],valid,source,now)
                self.triggers[side]=p['trigger']
                if not gate.allowed(now):clutch.release();continue
                pose=p['pose']
                if p['frame']=='world':
                    pose=controller_in_base(pose,self.kinematics.base_from_world(side))
                if clutch.origin is None:clutch.engage(pose,self.tcp(side))
                target=clutch.update(pose);msg=PoseStamped();msg.header.stamp=self.get_clock().now().to_msg();msg.header.frame_id=f'{side}_base_link'
                msg.pose.position.x,msg.pose.position.y,msg.pose.position.z=map(float,target.position)
                msg.pose.orientation.x,msg.pose.orientation.y,msg.pose.orientation.z,msg.pose.orientation.w=map(float,target.quaternion)
                self.poses[side].publish(msg)
            self.input_reason=self.decoder.reason
        except (ValueError,TransformException,RuntimeError) as exc:
            for side in SIDES:
                self.gates[side].input(False,False,time.monotonic(),time.monotonic());self.clutches[side].release()
            self.input_reason=str(exc)
            self.last_input_error=str(exc)
            self.get_logger().warning("Input blocked: "+str(exc),throttle_duration_sec=1.)

    def control(self):
        begin=time.monotonic();stamp=self.get_clock().now().to_msg();dt=begin-self.last_control;self.last_control=begin
        futures=[]
        try:
            futures=[self.pool.submit(self.readers[s].read) for s in SIDES]
            wait(futures);self.raw={}
            for side,f in zip(SIDES,futures):
                try:self.raw[side]=f.result()
                except Exception as exc:self.trip(RuntimeError(f'{side}: {exc}'))
            msg=JointState();msg.header.stamp=stamp
            for side,q in self.raw.items():
                self.gates[side].feedback(q[:6],begin)
                names,values=positions_to_joints(side,q);msg.name.extend(names);msg.position.extend(values)
            self.states.publish(msg);self.feedback_count+=1
            if self.sessions:
                def send(side):
                    gate=self.gates[side];q=self.raw[side]
                    def after_read(measured,acquired,now):
                        # The IK output already carries bounds, step and path
                        # validation. Send it unchanged, as the mock sink did.
                        target=gate.goal(now)
                        if target is not None:
                            self.tracking[side]=True
                            return target
                        if self.tracking[side]:
                            self.tracking[side]=False
                            return measured[:6]
                        return self.sessions[side].target
                    self.sessions[side].tick(dt,after_read,feedback=(q,begin))
                    def finger_goal(now):
                        return OPEN_POSITION*(1.-self.triggers[side]) if gate.allowed(now) else None
                    self.grippers[side].tick(q[6],begin,finger_goal)
                active=[s for s in SIDES if s in self.raw and s in self.sessions]
                futures=[self.pool.submit(send,s) for s in active];wait(futures)
                for side,f in zip(active,futures):
                    try:f.result()
                    except Exception as exc:self.trip(RuntimeError(f'{side}: {exc}'))
                accepted=JointState();accepted.header.stamp=stamp
                for side in SIDES:
                    if self.sessions[side].target is None or self.grippers[side].target is None:continue
                    accepted.name.extend(self.gates[side].names);accepted.position.extend(self.sessions[side].target)
                    accepted.name.append(f'{side}_gripper_motor');accepted.position.append(self.grippers[side].target)
                self.accepted.publish(accepted)
            self.max_work_ms=max(self.max_work_ms,(time.monotonic()-begin)*1000)
        except Exception as exc:
            for f in futures:
                try:f.result()
                except Exception:pass
            self.trip(exc)

    def publish_status(self):
        s={'drive':self.args.drive,'enabled':bool(self.sessions),'fault':self.fault,'controller_to_arm':CONTROLLER_TO_ARM,
            'arms':{side:{'vr_armed':g.enabled,'grip':g.grip,'blocked':g.blocked,'tracking':self.tracking[side],
                'gripper_enabled':side in self.grippers} for side,g in self.gates.items()},
            'input_count':self.input_count,'ik_count':self.ik_count,'feedback_count':self.feedback_count,
            'input_reason':self.input_reason,'last_input_error':self.last_input_error,'elapsed_s':time.monotonic()-self.start_time,'max_work_ms':self.max_work_ms,'raw':self.raw,'command_path':'VR -> Pinocchio IK -> motor MIT','ik_ready':all(self.count_publishers(f'/{side}/ik_targets')==1 for side in SIDES)}
        self.status.publish(String(data=json.dumps(s)))
        if self.args.status_file:
            path=Path(self.args.status_file);tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(s|{"timestamp":time.time()}));tmp.replace(path)

    def close(self):
        self.pool.shutdown(wait=True)
        if self.sdk is not None:self.sdk.close()
        for reader in self.status_readers.values():reader.close()
        for r in self.readers.values():r.close()

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--sdk',required=True);p.add_argument('--drive',action='store_true');p.add_argument('--status-file');args=p.parse_args()
    assert os.environ.get('ROS_DOMAIN_ID')=='75'
    node=None
    def stop_signal(*_):
        if node is not None and node.sessions:
            node.hold(None,Trigger.Response());node.stop_sessions()
            node.get_logger().warning('Shutdown requested while motors active: staying in HOLD')
        else:raise KeyboardInterrupt()
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    signal.signal(signal.SIGTERM,stop_signal);signal.signal(signal.SIGINT,stop_signal)
    node=HardwareVR(args)
    try:rclpy.spin(node)
    except KeyboardInterrupt:pass
    finally:
        node.close();node.destroy_node()
        if rclpy.ok():rclpy.shutdown()

if __name__=='__main__':main()
