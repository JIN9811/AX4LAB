"""Execution must discard a previous sampler pose before opening motor output."""
import importlib.util
import time
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import pytest
pytest.importorskip('rclpy')
import rclpy
from control_msgs.action import FollowJointTrajectory as FJT
from action_msgs.msg import GoalStatus
from sensor_msgs.msg import JointState
from trajectory_msgs.msg import JointTrajectoryPoint

@pytest.fixture
def proxy():
    spec=importlib.util.spec_from_file_location('planning_proxy_sync',Path(__file__).parents[1]/'tools/planning_execution.py')
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    rclpy.init();n=mod.PhysicalExecution();n.settle_timeout=.1
    names=[f'right_joint{i}' for i in range(1,7)]
    n.held=dict(zip(names,[.07,-.032,.002,.007,.084,-.021]));n.actual=dict(n.held)
    n.ready=lambda:True
    yield n,names
    n.action_workers.shutdown(wait=True);n.destroy_node();rclpy.shutdown()

def done(value):
    f=Future();f.set_result(value);return f

class Goal:
    is_cancel_requested=False
    def __init__(self,names,start,end):
        self.request=FJT.Goal();t=self.request.trajectory;t.joint_names=names
        a=JointTrajectoryPoint();a.positions=list(start)
        b=JointTrajectoryPoint();b.positions=list(end);b.time_from_start.nanosec=400000000
        t.points=[a,b];self.state=None
    def succeed(self):self.state='success'
    def abort(self):self.state='aborted'
    def canceled(self):self.state='canceled'
    def publish_feedback(self,msg):pass

class Sampler:
    """External action boundary; feedback can lag behind action success."""
    def __init__(self,node,names,mode='normal'):
        self.node=node;self.names=names;self.mode=mode;self.requests=[];self.active_during_seed=[]
    def wait_for_server(self,timeout_sec):return True
    def send_goal_async(self,g):
        positions=[list(p.positions) for p in g.trajectory.points]
        self.requests.append(positions)
        seed=all(p==positions[0] for p in positions)
        result=FJT.Result();result.error_code=0
        def get_result():
            if seed:
                self.active_during_seed.append(self.node.active['right'])
                # A successful virtual action alone does NOT prove joint-state
                # delivery. This callback is the real proxy's receive boundary.
                if self.mode!='missing_feedback':
                    msg=JointState();msg.header.stamp=self.node.get_clock().now().to_msg()
                    msg.name=self.names;msg.position=list(positions[-1])
                    if self.mode=='stale_feedback':msg.header.stamp.sec-=1
                    self.node.sampled(msg)
                if self.mode=='held_changed':self.node.held[self.names[0]]+=.02
            else:
                self.node.held=dict(zip(self.names,positions[-1]));self.node.actual=dict(self.node.held)
            return done(SimpleNamespace(status=GoalStatus.STATUS_SUCCEEDED,result=result))
        return done(SimpleNamespace(accepted=True,get_result_async=get_result,cancel_goal_async=lambda:done(None)))

def test_old_sampler_pose_is_replaced_at_hold_before_real_goal(proxy):
    n,names=proxy;start=list(n.held.values());end=[-.02,-.0305,.012,-.0028,-.0056,-.0018]
    sampler=Sampler(n,names);n.sampler_clients['right']=sampler
    h=Goal(names,start,end);result=n.execute('right',h)
    assert sampler.requests[0]==[start,start], 'Executed motion before resetting the stale virtual controller'
    assert sampler.active_during_seed==[False]
    assert sampler.requests[-1]==[start,end]
    assert h.state=='success' and result.error_code==0
    assert not n.planning_cancel_ids

@pytest.mark.parametrize('mode',['missing_feedback','stale_feedback','held_changed'])
def test_seed_ack_without_current_matching_state_cannot_enable_motion(proxy,mode):
    n,names=proxy;start=list(n.held.values());sampler=Sampler(n,names,mode);n.sampler_clients['right']=sampler
    h=Goal(names,start,[.1]*6);n.execute('right',h)
    assert h.state=='aborted'
    assert sampler.requests==[[start,start]], 'Real goal escaped the synchronization barrier'
    assert not n.active['right']


def test_explicit_cancel_publishes_measured_hold_for_only_that_arm(proxy):
    import json
    n,names=proxy;start=list(n.held.values())
    sampler=Sampler(n,names);n.sampler_clients['right']=sampler
    h=Goal(names,start,[.1]*6)
    send=sampler.send_goal_async
    def cancel_after_seed(g):
        result=send(g)
        if list(g.trajectory.points[-1].positions)!=start:h.is_cancel_requested=True
        return result
    sampler.send_goal_async=cancel_after_seed
    messages=[];n.pub=SimpleNamespace(publish=lambda m:messages.append(json.loads(m.data)))
    n.execute('right',h);n.publish()
    assert h.state=='canceled'
    event=messages[-1]
    assert set(event.get('planning_cancel_ids',{}))=={'right'}
    assert not event['allowed']['right']
    assert event['planning_cancel_ids']['right']
