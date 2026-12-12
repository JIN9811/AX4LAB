import sys
import time
import types
from unittest.mock import Mock
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_cancel_while_physics_paused_finishes_canceled(monkeypatch):
    monkeypatch.setitem(sys.modules,'rclpy',types.ModuleType('rclpy'))
    action=types.ModuleType('control_msgs.action')
    action.FollowJointTrajectory=types.SimpleNamespace(Result=types.SimpleNamespace(SUCCESSFUL=0,PATH_TOLERANCE_VIOLATED=-4))
    monkeypatch.setitem(sys.modules,'control_msgs.action',action)
    from runtime import Runtime
    instance=Runtime.__new__(Runtime)
    instance.closed=False;instance.executor=Mock();instance.last_step=time.monotonic()-2
    instance.actual={'j':.2};instance.target={'j':.9}
    instance.active={'arm':{'handle':types.SimpleNamespace(is_cancel_requested=True),'path':types.SimpleNamespace(names=['j'])}}
    calls=[]
    def finish(key,code,message,cancelled=False):
        calls.append(cancelled);instance.active.pop(key)
    instance.finish=finish;instance.publish=Mock()
    instance.update(None)
    assert calls==[True]
    assert instance.target['j']==.2
