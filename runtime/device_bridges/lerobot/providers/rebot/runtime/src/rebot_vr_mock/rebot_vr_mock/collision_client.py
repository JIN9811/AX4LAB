"""Asynchronous paired collision checking; never block the motor feedback loop."""
import threading,time,math
from sensor_msgs.msg import JointState
from rclpy.node import Node
from rclpy.executors import SingleThreadedExecutor
from .hardware_observation import positions_to_joints

# RS-00 and RS-06 MIT position fields span +/-4pi in 16 bits.
# Allow one transmitted-position quantum, not a user-tuned joint offset.
POSITION_QUANTUM=8.*math.pi/65535.

def within_envelope(current,start,goal):
    return all(min(a,b)-POSITION_QUANTUM<=q<=max(a,b)+POSITION_QUANTUM
        for side in ('left','right') for q,a,b in zip(current[side],start[side],goal[side]))

class CollisionClient:
    def __init__(self):
        self.node=Node('physical_collision_client');self.sequence=0
        self.pending={};self.result=None;self.lock=threading.Lock();self.generation=0;self.commanded=None;self.active=None
        self.pub=self.node.create_publisher(JointState,'/hardware/proposed_pair',1)
        self.sub=self.node.create_subscription(JointState,'/hardware/checked_pair',self.receive,1)
        self.executor=SingleThreadedExecutor();self.executor.add_node(self.node)
        self.thread=threading.Thread(target=self.executor.spin,daemon=True);self.thread.start()
        self.reason='waiting for combined collision check'
    def receive(self,msg):
        with self.lock:
            record=self.pending.pop(msg.header.frame_id,None)
            if record is None:return
            request,plan=record
            if plan['generation']!=self.generation:return
            if self.result and int(msg.header.frame_id)<=self.result['sequence']:return
            valid=list(msg.name)==list(request.name) and list(msg.position)==list(request.position)
            self.result=plan|{'checked':valid,'sequence':int(msg.header.frame_id)}
            self.reason='combined path accepted' if valid else 'combined collision/bounds check rejected'
    def submit(self,current,targets,stamp,acquired,moving,ik_stamps):
        with self.lock:
            self.sequence+=1
            msg=JointState();msg.header.stamp=stamp;msg.header.frame_id=str(self.sequence)
            for prefix,raw in [('start/',current),('goal/',targets)]:
                for side in ('left','right'):
                    names,positions=positions_to_joints(side,raw[side])
                    msg.name.extend(prefix+n for n in names);msg.position.extend(positions)
            plan={'targets':targets,'start':{s:list(q) for s,q in current.items()},'acquired':acquired,'moving':moving,'ik_stamps':ik_stamps,'generation':self.generation}
            self.pending[msg.header.frame_id]=(msg,plan)
            for key in list(self.pending):
                if int(key)<self.sequence-16:del self.pending[key]
        self.pub.publish(msg)
    def latest(self,now,current):
        with self.lock:
            result=self.result if self.result is not None else self.active
            if not result or not 0<=now-result['acquired']<=.1:
                self.reason='no fresh collision approval; hold'
                return None
            if not within_envelope(current,result['start'],result['targets']):
                self.reason='measured state left checked envelope; hold'
                return None
            return result.copy()
    def applied(self,targets,plan=None):
        value=tuple(tuple(targets[s]) for s in ('left','right'))
        with self.lock:
            if value!=self.commanded:
                self.commanded=value;self.generation+=1
                self.pending.clear();self.result=None
                self.active=plan if plan and plan["checked"] else None
    def close(self):
        self.executor.shutdown(timeout_sec=2);self.thread.join(timeout=2);self.node.destroy_node()
