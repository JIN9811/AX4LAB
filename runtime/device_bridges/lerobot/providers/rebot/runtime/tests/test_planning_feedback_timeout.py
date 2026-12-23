import time
from types import SimpleNamespace as NS
import pytest
from planning_execution import PhysicalExecution, RecoveryGate
from rebot_vr_mock.side_identity import SIDE_SCHEMA
from sensor_msgs.msg import JointState

def test_source_age_uses_configured_feedback_wait():
 n=NS(feedback_timeout=.25,get_clock=lambda:NS(now=lambda:NS(nanoseconds=100000000000)))
 m=JointState();m.name=['left_joint1'];m.position=[.1];m.header.stamp.sec=99;m.header.stamp.nanosec=800000000
 assert PhysicalExecution.sample(n,m)=={'left_joint1':.1}
 m.header.stamp.nanosec=700000000
 with pytest.raises(ValueError):PhysicalExecution.sample(n,m)

def test_callback_wait_allows_short_gap_but_preserves_fault_and_hold_checks():
 now=time.monotonic()
 n=NS(rearm_active=False,rearm_hold=False,recovery_gate=RecoveryGate(),
      feedback_timeout=.25,held_time=now-.2,actual_time=now-.2,output_time=now,
  output=dict(enabled=True,fault='',hold_requested=False,planning_support=True,side_schema=SIDE_SCHEMA),
  get_parameter=lambda _:NS(value=False))
 assert PhysicalExecution.ready(n)
 n.actual_time=now-.3;assert not PhysicalExecution.ready(n)
 n.actual_time=now;n.output['fault']='motor fault';assert not PhysicalExecution.ready(n)
 n.output['fault']='';n.output['hold_requested']=True;assert not PhysicalExecution.ready(n)


@pytest.mark.parametrize("callback,field", [("commands","held"), ("measured","actual")])
def test_delayed_sample_does_not_expire_or_refresh_newer_feedback(callback, field):
    import threading
    from types import MethodType
    n = NS(feedback_timeout=.25, get_clock=lambda:NS(now=lambda:NS(nanoseconds=100000000000)),
           lock=threading.RLock(),feedback_stamps={})
    for method in ("motor_sample","sample","observation_time"):
        setattr(n, method, MethodType(getattr(PhysicalExecution,method), n))
    send=MethodType(getattr(PhysicalExecution,callback),n)
    msg=JointState()
    msg.name=['left_joint1']
    msg.position=[.25]
    msg.header.stamp.sec=99
    msg.header.stamp.nanosec=900000000
    send(msg)
    first=getattr(n,field+'_time')
    msg.header.stamp.nanosec=300000000
    msg.position=[.9]
    send(msg)
    assert getattr(n,field)=={'left_joint1':.25} and getattr(n,field+'_time')==first
    msg.header.stamp.nanosec=950000000
    msg.position=[]
    send(msg)
    assert getattr(n,field+'_time')==float('-inf')
