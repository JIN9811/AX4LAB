"""Start and restart own the service lifecycle. Only 'rviz' asks for a GUI."""
import contextlib
import sys
from types import SimpleNamespace

import pytest
import planning

@pytest.mark.parametrize('cmd', [['start'], ['restart'], ['start','--headless'], ['restart','--headless']])
def test_cli_starts_only_required_services(monkeypatch,cmd):
    events=[]
    class Fake(planning.Manager):
        def stop(self): events.append('stop')
        def start(self): self.start_companions()
        def ensure_search(self):events.append('service')
        def rviz(self):events.append('viewer')
        def reconnect_tracking(self):events.append('tracking')
        def wait_auxiliary(self):events.append('wait')
    monkeypatch.setitem(sys.modules,'planning_operator',SimpleNamespace(start=lambda: events.append('operator')))
    monkeypatch.setattr(planning,'lifecycle_lock',contextlib.nullcontext)
    monkeypatch.setattr(planning,'Manager',Fake)
    monkeypatch.setattr(sys,'argv',['rebot-planning',*cmd])
    planning.main()
    assert events==(['stop'] if cmd[0]=='restart' else [])+['service','operator','tracking','wait']

def test_explicit_rviz_remains_available(monkeypatch):
    events=[]
    monkeypatch.setattr(planning,'lifecycle_lock',contextlib.nullcontext)
    monkeypatch.setattr(planning.Manager,'rviz',lambda self:events.append('viewer'))
    monkeypatch.setattr(sys,'argv',['rebot-planning','rviz'])
    planning.main()
    assert events==['viewer']
