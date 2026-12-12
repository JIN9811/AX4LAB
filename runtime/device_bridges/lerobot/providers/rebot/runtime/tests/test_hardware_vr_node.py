"""Direct IK routing and input/command lease expiry; no CAN connection."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
from concurrent.futures import ThreadPoolExecutor
import pytest
pytest.importorskip('rclpy')
from builtin_interfaces.msg import Time
from rebot_vr_mock.hardware_vr_gate import HardwareVRGate
p=Path(__file__).parents[1]/'tools/hardware_vr.py'
spec=importlib.util.spec_from_file_location('hardware_vr_tool',p);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class Publisher:
    def __init__(self):self.messages=[]
    def publish(self,m):self.messages.append(m)

def gate(side):
    g=HardwareVRGate(side);g.feedback((0.,.01,.01,0.,0.,0.),10.)
    g.input(False,True,10.,10.);g.enable(10.);g.input(True,True,10.01,10.01)
    g.ik((.01,.01,.01,0.,0.,0.),10.04);return g

@pytest.mark.parametrize('delay,expected',[(0.,.03),(.095,0.)])
def test_direct_ik_to_motor_without_second_approval(monkeypatch,delay,expected):
    clock=[10.05];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    q=[0.,.01,.01,0.,0.,0.,.2]
    sessions={s:NS(target=q[:6]) for s in module.SIDES};fingers={s:NS(target=.2) for s in module.SIDES}
    gates={s:gate(s) for s in module.SIDES}
    for g in gates.values():g.ik((.03,.01,.01,0.,0.,0.),10.04)
    for side in module.SIDES:
        def tick(dt,provider,feedback,side=side):
            sessions[side].target=list(provider(*feedback,clock[0]));return q
        sessions[side].tick=tick
        def finger(pos,acquired,provider,side=side):
            goal=provider(clock[0]);fingers[side].target=pos if goal is None else goal
        fingers[side].tick=finger
    def read():
        clock[0]=10.05+delay
        return q.copy()
    node=NS(sessions=sessions,grippers=fingers,gates=gates,
        readers={s:NS(read=read) for s in module.SIDES},tracking={s:False for s in module.SIDES},
        triggers={s:1. for s in module.SIDES},last_control=10.03,
        get_clock=lambda:NS(now=lambda:NS(to_msg=lambda:Time(sec=100))),states=Publisher(),accepted=Publisher(),
        raw={},feedback_count=0,max_work_ms=0,trip=lambda e:pytest.fail(str(e)))
    node.collision=NS(submit=lambda *a:None,latest=lambda *a:None,applied=lambda *a:None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        node.pool=pool;module.HardwareVR.control(node)
    assert all(s.target[0]==expected for s in sessions.values())
    assert all(g.target==0. for g in fingers.values())


def test_real_ros_node_constructs_with_stubbed_devices(monkeypatch):
    import rclpy
    monkeypatch.setattr(module,'resolve_channels',lambda _:dict(left='test0',right='test1'))
    monkeypatch.setattr(module,'PositionReader',lambda _:NS(close=lambda:None))
    monkeypatch.setattr(module,'RSStatus',lambda _:NS(close=lambda:None))
    monkeypatch.setattr(module,'SDKReader',lambda _:NS(start=lambda:None,close=lambda:None))
    rclpy.init()
    try:
        node=module.HardwareVR(NS(drive=True,sdk='unused',status_file=None))
        try:assert set(node.input_guards)=={'left','right'}
        finally:node.close();node.destroy_node()
    finally:rclpy.shutdown()


def test_old_pair_cannot_be_applied_from_a_different_measured_envelope():
    from rebot_vr_mock.collision_client import within_envelope
    start={s:[0.]*7 for s in module.SIDES};goal={s:[.01]*7 for s in module.SIDES}
    current={s:[.005]*7 for s in module.SIDES}
    assert within_envelope(current,start,goal)
    current['right'][6]=.02
    assert not within_envelope(current,start,goal)


def test_applied_plan_stays_live_until_fresh_replacement_or_expiry():
    import threading
    from rebot_vr_mock.collision_client import CollisionClient
    q={s:[0.]*7 for s in module.SIDES};targets={s:[.01]*7 for s in module.SIDES}
    plan={'targets':targets,'start':q,'acquired':10.,'checked':True}
    client=object.__new__(CollisionClient)
    client.lock=threading.Lock();client.commanded=None;client.generation=0;client.pending={'old':1};client.result=None;client.active=None
    client.applied(targets,plan)
    assert client.pending=={} and client.generation==1
    assert client.latest(10.05,q)==plan
    assert client.latest(10.11,q) is None


def test_renamed_mount_routes_entire_controller_and_trigger_to_same_arm(monkeypatch):
    from rebot_vr_mock.control import Clutch,InputGuard,Pose
    monkeypatch.setattr(module.time,'monotonic',lambda:10.05)
    monkeypatch.setattr(module.time,'time',lambda:100.)
    packets=[]
    for side,position,trigger in [('left',[1,2,3],.2),('right',[4,5,6],.8)]:
        packets.append({'type':'input','packet':{'side':side,'seq':1,'timestamp':100.,'tracking_valid':True,
            'grip':True,'trigger':trigger,'position':position,'quaternion':[0,0,0,1],'frame':'robot'}})
    node=NS(sdk=NS(inbox=NS(take=lambda:[('frame','d','unused',100.,10.05)])),
        decoder=NS(feed=lambda *a,**kw:packets,expire=lambda *a,**kw:[],reason='test'),
        gates={s:gate(s) for s in module.SIDES},clutches={s:Clutch() for s in module.SIDES},
        input_guards={s:InputGuard() for s in module.SIDES},triggers={},input_count=0,
        tcp=lambda _:Pose((0,0,0),(0,0,0,1)),poses={s:Publisher() for s in module.SIDES},
        get_clock=lambda:NS(now=lambda:NS(to_msg=lambda:Time(sec=100))),get_logger=lambda:NS(warning=lambda *a,**k:pytest.fail(str(a))))
    module.HardwareVR.input_tick(node)
    assert node.triggers=={'left':.2,'right':.8}
    assert node.clutches['left'].origin.position==(1,2,3)
    assert node.clutches['right'].origin.position==(4,5,6)
    assert node.poses['right'].messages[-1].header.frame_id=='right_base_link'
