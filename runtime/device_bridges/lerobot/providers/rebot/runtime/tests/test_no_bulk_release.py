"""Exercise actual runtime nodes with simulated CAN devices. No hardware traffic."""
import importlib.util,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
pytest.importorskip('rclpy')
import rclpy
from rebot_vr_mock.hardware_hold import MotorFault
from test_hardware_hold import Reader
ROOT=Path(__file__).parents[1]
def load(name):
 spec=importlib.util.spec_from_file_location(name,ROOT/'tools'/f'{name}.py')
 m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
sink=load('hardware_sink')
class Status:
 def __init__(self):self.bad=None;self.calls=[]
 def __call__(self,ids,*args,timeout_s=.08):
  self.calls.append(ids)
  if self.bad in ids:raise MotorFault(self.bad,16)
  return {mid:0 for mid in ids}
 def close(self):pass
@pytest.fixture
def node(monkeypatch,request):
 readers={s:Reader() for s in ['left','right']};statuses={s:Status() for s in readers}
 for side,r in readers.items():
  r.side=side
  r.pool=ThreadPoolExecutor(max_workers=7)
  r.close=r.pool.shutdown
  r.motors[6].robstride_get_param_f32_host_id=lambda *a:0.
 monkeypatch.setattr(sink,'resolve_channels',lambda _:dict(left='left',right='right'))
 # Simulated readers already report relative opening radians.
 monkeypatch.setattr(sink,'Reader',lambda ch,zero,side,anchor:readers[ch])
 monkeypatch.setattr(sink,'RSStatus',lambda ch:statuses[ch])
 rclpy.init();n=sink.MotorSink(NS(drive=True,status_file=None,**getattr(request,'param',{})))
 try:yield n
 finally:n.close();n.destroy_node();rclpy.shutdown()
def tick(n):n.last=time.monotonic()-.01;n.tick()
def assert_no_release(n):
 for r in n.readers.values():
  assert not any(c[0]=='disable' for m in r.motors for c in m.calls)
def test_fault_does_not_disable_other_motors_or_clear_hold_sessions(node):
 n=node;n.start_motors();n.status_readers['left'].bad=2
 tick(n)
 assert n.sessions['left'].isolated=={2}
 assert n.fault and n.hold_requested
 count=len(n.readers['left'].motors[1].calls)
 healthy_count=len(n.readers['right'].motors[0].calls)
 tick(n)
 assert len(n.readers['left'].motors[1].calls)==count
 assert len(n.readers['right'].motors[0].calls)>healthy_count
 assert len(n.sessions)==2
 assert_no_release(n)
def test_missing_one_arm_feedback_does_not_stop_other_arm_hold(node):
 n=node;n.start_motors()
 def fail():raise TimeoutError('left bus unavailable')
 n.readers['left'].read=fail
 count=len(n.readers['right'].motors[0].calls);tick(n);tick(n)
 assert n.fault and len(n.readers['right'].motors[0].calls)>count
 assert_no_release(n)
def test_close_and_hold_never_send_motor_release(node):
 n=node;n.start_motors();n.hold(None,NS());tick(n)
 before=[len(m.calls) for r in n.readers.values() for m in r.motors]
 n.close()
 assert [len(m.calls) for r in n.readers.values() for m in r.motors]==before
 assert_no_release(n)
def test_legacy_fault_and_close_do_not_release_motors():
 m=load('hardware_vr');events=[]
 o=NS(stop=lambda:events.append('hold'))
 n=NS(fault='',sessions={'left':o,'right':o},grippers={},
      hold=lambda *a:events.append('input_hold'),get_logger=lambda:NS(error=lambda *_:None))
 n.stop_sessions=lambda:m.HardwareVR.stop_sessions(n)
 m.HardwareVR.trip(n,MotorFault(2,16))
 assert events==['input_hold','hold','hold']
 assert len(n.sessions)==2

def test_launcher_stop_closes_native_then_owner_without_torque_off(monkeypatch,tmp_path):
    m=load('physical');calls=[]
    monkeypatch.setattr(m,'RUNTIME',tmp_path);monkeypatch.setattr(m,'PID',tmp_path/'pid')
    monkeypatch.setattr(m,'container',lambda:None)
    monkeypatch.setattr(m,'matching_processes',lambda path:[123] if path.name=='hardware_sink.py' else [])
    monkeypatch.setattr(m,'terminate',lambda p:calls.append(('terminate',p)))
    monkeypatch.setattr(m,'run',lambda *args,**kwargs:(calls.append(args) or NS(stdout='success=True')))
    m.stop()
    assert calls[0][-2:]==(str(m.NATIVE),'stop')
    assert calls[1]==('terminate',[123])
    assert calls[2:]==[('terminate',[])]*3  # bridge, broker, SDK
    assert 'torque' not in repr(calls)

def test_failed_native_cleanup_does_not_start_another_controller(monkeypatch):
    m=load('physical')
    monkeypatch.setattr(m,'close_owner',lambda:pytest.fail('native still cleaning up'))
    def fail(*a,**kw):raise RuntimeError('native still alive')
    monkeypatch.setattr(m,'run',fail)
    with pytest.raises(RuntimeError,match='native still alive'):m.stop()
