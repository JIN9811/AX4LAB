import importlib.util
from pathlib import Path
import pytest

ROOT=Path(__file__).parents[1]
spec=importlib.util.spec_from_file_location('teach_cli',ROOT/'tools/planning.py')
cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)

@pytest.mark.parametrize('op',['teach-start','teach-stop','teach-save'])
def test_teaching_cli_only_calls_existing_owner(monkeypatch,op):
    m=cli.Manager();calls=[]
    m.owners=lambda:[123]
    monkeypatch.setattr(cli,'ros_command',lambda args:args)
    monkeypatch.setattr(cli,'run',lambda args:calls.append(args) or 'ok')
    m.teach(op,'left','utm_entry' if op=='teach-save' else None)
    assert len(calls)==1 and calls[0][2:5]==[op,'--arm','left']
    assert ('--name' in calls[0])==(op=='teach-save')


def test_teaching_cli_never_autostarts_motors():
    m=cli.Manager();m.owners=lambda:[]
    with pytest.raises(RuntimeError,match='start first'):m.teach('teach-start','both')
