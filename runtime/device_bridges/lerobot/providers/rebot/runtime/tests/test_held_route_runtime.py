"""Pure subprocess doubles; never starts Docker or accesses robot services."""
from pathlib import Path
from types import SimpleNamespace as N
import pytest
import held_route_runtime as runtime


def test_diagnostic_write_failure_still_cleans_up_planner(monkeypatch,tmp_path):
    calls=[];folder=tmp_path/'result';folder.mkdir();(folder/'face-6.json').write_text('{"success":true}')
    monkeypatch.setattr(runtime.subprocess,'run',lambda args,**kw:calls.append(args))
    monkeypatch.setattr(runtime.subprocess,'Popen',lambda args,**kw:N(returncode=0,poll=lambda:0))
    original=Path.open
    def open_path(self,*args,**kwargs):
        if self.name=='moveit.log':raise OSError('diagnostic disk failure')
        return original(self,*args,**kwargs)
    monkeypatch.setattr(Path,'open',open_path)
    assert runtime.run_planner(tmp_path,folder,6)=={'success':True}
    assert any(args[:2]==['docker','stop'] for args in calls)


def test_launch_failure_retains_server_log_before_removing_container(monkeypatch,tmp_path):
    alive=True
    def command(args,**kwargs):
        nonlocal alive
        if args[:2]==['docker','run']:
            # A launch error exits PID 1 immediately. Docker --rm would erase it.
            alive='--rm' not in args
        elif args[:2]==['docker','logs']:
            kwargs['stdout'].write('empty recovery parameter' if alive else 'No such container')
        elif args[:2]==['docker','rm']:
            alive=False
        return N(returncode=0)
    monkeypatch.setattr(runtime.subprocess,'run',command)
    monkeypatch.setattr(runtime.subprocess,'Popen',lambda *a,**kw:N(returncode=1,poll=lambda:1))
    folder=tmp_path/'result'
    with pytest.raises(RuntimeError):runtime.run_planner(tmp_path,folder,6)
    assert (folder/'moveit.log').read_text()=='empty recovery parameter'
    assert not alive
